FROM golang:1.27.5-alpine AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY *.go *.sql ./
COPY postings/*.sql ./postings/
RUN go test ./... && go vet ./... && CGO_ENABLED=0 go build -trimpath -buildvcs=false -ldflags="-s -w" -o /rk .
FROM scratch
USER 10001:10001
COPY --from=build /rk /rk
ENV GOMAXPROCS=1 GOMEMLIMIT=20MiB
EXPOSE 8080
ENTRYPOINT ["/rk"]
