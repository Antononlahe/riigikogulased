// Local capacity probe for XV Riigikogu. Only read data from the disposable replay.
package main

import (
	"context"
	"database/sql"
	_ "embed"
	"encoding/json"
	"fmt"
	_ "github.com/lib/pq"
	"log"
	"mime"
	"net/http"
	"net/url"
	"os"
	"path"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

//go:embed general.sql
var general string

//go:embed party.sql
var party string

//go:embed browse.sql
var browse string

//go:embed health.sql
var health string

//go:embed postings/word.sql
var indexedWord string

//go:embed postings/pair.sql
var indexedPair string

//go:embed postings/browse.sql
var indexedBrowse string

//go:embed postings/ready.sql
var snapshotHealth string
var simpleWord = regexp.MustCompile("^[a-zA-ZõäöüšžÕÄÖÜŠŽ]{2,48}$")

// Activate this only on an immutable XV database with its own matching index.
var frozenXV = os.Getenv("RK_FROZEN_INDEX") == "xv"

func frozenQuery(term, fallback string) string {
	if !frozenXV {
		return fallback
	}
	if simpleWord.MatchString(term) {
		return indexedWord
	}
	a, b, ok := strings.Cut(term, " ")
	if ok && simpleWord.MatchString(a) && simpleWord.MatchString(b) &&
		!strings.EqualFold(a, "or") && !strings.EqualFold(b, "or") {
		return indexedPair
	}
	return fallback
}

type server struct {
	pool *sql.DB
	root *os.Root
}

var words = regexp.MustCompile(`[\pL\pN]{2,}`)
var grade = regexp.MustCompile(`^(.*[aeiouõäöüšžlnr])(tt|kk|pp|[tkpbdg])[aeiouõäöü]*$`)
var change = map[string]string{"tt": "t", "kk": "k", "pp": "p", "t": "d", "k": "g", "p": "b", "d": "t", "g": "k", "b": "p"}

func variant(s string) string {
	if m := grade.FindStringSubmatch(s); m != nil {
		return m[1] + change[m[2]]
	}
	return ""
}
func highlight(s string) string {
	seen := map[string]bool{}
	parts := []string{}
	add := func(term string) {
		if term != "" && !seen[term] {
			seen[term] = true
			parts = append(parts, term+":*")
		}
	}
	for _, term := range words.FindAllString(strings.ToLower(s), -1) {
		n := utf8.RuneCountInString(term)
		add(term)
		if n >= 4 {
			add(variant(term))
		}
		if n >= 6 && strings.HasSuffix(term, "ne") {
			add(strings.TrimSuffix(term, "ne"))
		}
		if n >= 6 && strings.HasSuffix(term, "ma") {
			root := strings.TrimSuffix(term, "ma")
			add(root)
			add(variant(root))
		}
	}
	return strings.Join(parts, " | ")
}
func intarg(q url.Values, name string) int {
	n, e := strconv.Atoi(q.Get(name))
	if e != nil || n < 1 {
		return 0
	}
	return n
}
func maybe(v string) any {
	if v == "" {
		return nil
	}
	return v
}
func optional(v int) any {
	if v == 0 {
		return nil
	}
	return v
}

type object = map[string]any

func records(rows *sql.Rows) ([]object, any, error) {
	defer rows.Close()
	names, e := rows.Columns()
	if e != nil {
		return nil, nil, e
	}
	values := make([]any, len(names))
	ptr := make([]any, len(names))
	for i := range ptr {
		ptr[i] = &values[i]
	}
	all := make([]object, 0)
	var total any = 0
	for rows.Next() {
		if e = rows.Scan(ptr...); e != nil {
			return nil, nil, e
		}
		row := object{}
		for i, name := range names {
			v := values[i]
			if name == "total" {
				total = v
				continue
			}
			switch x := v.(type) {
			case time.Time:
				v = x.UTC().Format("2006-01-02T15:04:05.000Z")
			case []byte:
				v = string(x)
			}
			row[name] = v
		}
		all = append(all, row)
	}
	return all, total, rows.Err()
}
func (s server) speeches(ctx context.Context, q url.Values) (object, error) {
	text := strings.TrimSpace(q.Get("q"))
	member := intarg(q, "memberId")
	off := intarg(q, "offset")
	if utf8.RuneCountInString(text) >= 2 {
		if len(text) > 1500 {
			return nil, fmt.Errorf("query too long")
		}
		exact := q.Get("exact") == "1"
		limit := intarg(q, "limit")
		if limit == 0 || limit > 50 {
			limit = 20
		}
		rx := `\m` + regexp.QuoteMeta(text)
		hq := ""
		if exact {
			rx += `\M`
		} else {
			hq = highlight(text)
		}
		stmt := general
		if q.Get("party") != "" {
			stmt = party
		}
		options := "StartSel=[[hl]], StopSel=[[/hl]], MaxFragments=2, FragmentDelimiter= … , MinWords=5, MaxWords=20, ShortWord=2"
		stmt = frozenQuery(text, stmt)
		rows, err := s.pool.QueryContext(ctx, stmt, text, rx, limit, options, hq, optional(member), maybe(q.Get("party")), off, exact)
		if err != nil {
			return nil, err
		}
		hits, total, err := records(rows)
		return object{"hits": hits, "total": total}, err
	}
	if member == 0 {
		return object{"hits": []string{}, "items": []string{}}, nil
	}
	order := "spoken_at DESC NULLS LAST"
	switch q.Get("sort") {
	case "oldest":
		order = "spoken_at ASC NULLS LAST"
	case "longest":
		order = "length(text) DESC"
	}
	stmt := browse
	if frozenXV {
		stmt = indexedBrowse
		if q.Get("sort") == "longest" {
			order = "chars DESC"
		}
	}
	rows, err := s.pool.QueryContext(ctx, strings.Replace(stmt, "__ORDER__", order, 1), member, optional(intarg(q, "year")), maybe(q.Get("type")), off)
	if err != nil {
		return nil, err
	}
	list, _, err := records(rows)
	return object{"items": list}, err
}
func (s server) api(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	ctx, cancel := context.WithTimeout(r.Context(), 25*time.Second)
	defer cancel()
	switch r.URL.Path {
	case "/api/health":
		var good bool
		query := health
		if frozenXV {
			query = snapshotHealth
		}
		if err := s.pool.QueryRowContext(ctx, query).Scan(&good); err != nil || !good {
			w.WriteHeader(503)
		}
		json.NewEncoder(w).Encode(object{"ok": good, "release": "probe-xv"})
	case "/api/speeches":
		result, err := s.speeches(ctx, r.URL.Query())
		if err != nil {
			w.WriteHeader(503)
			json.NewEncoder(w).Encode(object{"error": "query failed"})
			return
		}
		json.NewEncoder(w).Encode(result)
	default:
		http.NotFound(w, r)
	}
}
func acceptsGzip(list string) bool {
	for _, part := range strings.Split(list, ",") {
		name, params, _ := strings.Cut(part, ";")
		if !strings.EqualFold(strings.TrimSpace(name), "gzip") {
			continue
		}
		for _, param := range strings.Split(params, ";") {
			k, v, ok := strings.Cut(param, "=")
			if ok && strings.EqualFold(strings.TrimSpace(k), "q") {
				n, e := strconv.ParseFloat(strings.TrimSpace(v), 64)
				return e == nil && n > 0 && n <= 1
			}
		}
		return true
	}
	return false
}

func (s server) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if r.Method != "GET" && r.Method != "HEAD" {
		w.WriteHeader(405)
		return
	}
	if strings.HasPrefix(r.URL.Path, "/api/") {
		s.api(w, r)
		return
	}
	name := strings.Trim(path.Clean("/"+r.URL.Path), "/")
	if name == "" {
		name = "index"
	}
	if (name == "valimised" || name == "en/valimised") && r.URL.Query().Get("year") == "2023" {
		name += "-2023"
	}
	if path.Ext(name) == "" {
		name += ".html"
	}
	if strings.Contains(name, "\\") || strings.HasSuffix(name, ".gz") || strings.Contains(name, "..") {
		http.NotFound(w, r)
		return
	}
	if r.Header.Get("RSC") == "1" && strings.HasSuffix(name, ".html") {
		// This prototype uses full document navigation. Do not send stale flight data.
		w.Header().Set("Vary", "RSC")
		w.Header().Set("Cache-Control", "no-store")
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		w.WriteHeader(http.StatusOK)
		return
	}
	w.Header().Set("Vary", "Accept-Encoding, RSC")
	if strings.HasPrefix(name, "_next/static/") {
		w.Header().Set("Cache-Control", "public, max-age=31536000, immutable")
	} else {
		w.Header().Set("Cache-Control", "no-cache")
	}
	var f *os.File
	if acceptsGzip(r.Header.Get("Accept-Encoding")) {
		f, _ = s.root.Open(name + ".gz")
		if f != nil {
			w.Header().Set("Content-Encoding", "gzip")
		}
	}
	if f == nil {
		f, _ = s.root.Open(name)
	}
	if f == nil {
		http.NotFound(w, r)
		return
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil || !info.Mode().IsRegular() {
		http.NotFound(w, r)
		return
	}
	if typ := mime.TypeByExtension(path.Ext(name)); typ != "" {
		w.Header().Set("Content-Type", typ)
	}
	http.ServeContent(w, r, name, info.ModTime(), f)
}
func main() {
	root, err := os.OpenRoot("/site")
	if err != nil {
		log.Fatal(err)
	}
	defer root.Close()
	if f, err := root.Stat("index.html"); err != nil || !f.Mode().IsRegular() {
		log.Fatal("Missing local snapshot")
	}
	db, err := sql.Open("postgres", os.Getenv("DATABASE_URL"))
	if err != nil {
		log.Fatal("invalid configuration")
	}
	defer db.Close()
	db.SetMaxOpenConns(3)
	db.SetMaxIdleConns(1)
	db.SetConnMaxIdleTime(10 * time.Second)
	srv := http.Server{Addr: ":8080", Handler: server{db, root}, ReadHeaderTimeout: 4 * time.Second, IdleTimeout: 30 * time.Second, WriteTimeout: 30 * time.Second}
	log.Fatal(srv.ListenAndServe())
}
