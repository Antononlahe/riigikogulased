package main

import (
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestIndexScope(t *testing.T) {
	before := frozenXV
	defer func() { frozenXV = before }()
	frozenXV = true
	for _, s := range []string{"KÄRpima", "kool", "liit", "TÕDE", "õpilane"} {
		if frozenQuery(s, general) != indexedWord {
			t.Errorf("wrong route %s", s)
		}
	}
	if frozenQuery("Eesti keel", general) != indexedPair {
		t.Error("pair")
	}
	for _, s := range []string{"x", "kool.*", "test test test", "test OR", "OR test", "hi  there", "a b", "kool-õpe", "õäa!", strings.Repeat("a", 49)} {
		if frozenQuery(s, party) != party {
			t.Errorf("unsupported %s", s)
		}
	}
	frozenXV = false
	if frozenQuery("kool", general) != general {
		t.Error("snapshot is opt-in")
	}
}
func TestServingFiles(t *testing.T) {
	dir := t.TempDir()
	for file, content := range map[string]string{"index.html": "home", "index.html.gz": "encoded", "valimised-2023.html": "votes"} {
		if err := os.WriteFile(filepath.Join(dir, file), []byte(content), 0600); err != nil {
			t.Fatal(err)
		}
	}
	root, err := os.OpenRoot(dir)
	if err != nil {
		t.Fatal(err)
	}
	defer root.Close()
	srv := server{root: root}
	for _, tc := range []struct {
		method, path, accept string
		want                 int
		body                 string
	}{
		{"GET", "/", "", 200, "home"}, {"GET", "/", "gzip, deflate", 200, "encoded"},
		{"GET", "/", "gzip;q=0", 200, "home"}, {"POST", "/", "", 405, ""}, {"HEAD", "/", "", 200, ""},
		{"GET", "/valimised?year=2023", "", 200, "votes"}, {"GET", "/missing", "", 404, ""},
		{"GET", "/index.html.gz", "", 404, ""}, {"GET", "/api/other", "", 404, ""},
	} {
		r := httptest.NewRequest(tc.method, tc.path, nil)
		r.Header.Set("Accept-Encoding", tc.accept)
		w := httptest.NewRecorder()
		srv.ServeHTTP(w, r)
		if w.Code != tc.want || (w.Code == http.StatusOK && w.Body.String() != tc.body) {
			t.Errorf("%s %s (%s) -> %d %q", tc.method, tc.path, tc.accept, w.Code, w.Body.String())
		}
	}
}
