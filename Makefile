# make build    the Daemon and its two small helpers, in bin/
# make test     every test
# make try      run everything from here, with a pretend controller and throwaway settings
# make install  PREFIX=/usr/local, for a Linux without Guix
# make mac      Lampboard.app; run it on a Mac. CERTIFICATE="name of a signing certificate" is optional
# make install-mac   the same, then puts it in Applications and opens it

PREFIX ?= /usr/local
SHARE = $(DESTDIR)$(PREFIX)/share
MAC_APP = /Applications/Lampboard.app

.PHONY: build test test-go test-editor data try install mac install-mac clean

build:
	go build -o bin/ ./cmd/...

test: test-go test-editor

test-go:
	go vet ./...
	go test -race ./...

test-editor:
	cd editor && ruff check . && ruff format --check . && mypy && QT_QPA_PLATFORM=offscreen python3 -m pytest -q

data:
	python3 tools/make_data.py /usr/include/X11

try:
	tools/try_it.sh

install: build
	install -Dm755 -t $(DESTDIR)$(PREFIX)/bin bin/lampboard-daemon bin/lampboard bin/lampboard-lock
	install -d $(SHARE)/lampboard/editor $(SHARE)/lampboard/shared
	cp -r shared/schema shared/data $(SHARE)/lampboard/shared/
	install -Dm644 -t $(SHARE)/lampboard/editor/lampboard_editor editor/lampboard_editor/*.py editor/lampboard_editor/*.png
	install -Dm644 -t $(SHARE)/applications packaging/linux/lampboard-editor.desktop
	install -Dm644 -t $(SHARE)/icons/hicolor/scalable/apps packaging/linux/lampboard.svg
	printf '#!/bin/sh\nLAMPBOARD_SHARED=%s PYTHONPATH=%s exec python3 -m lampboard_editor "$$@"\n' \
	  $(PREFIX)/share/lampboard/shared $(PREFIX)/share/lampboard/editor > bin/lampboard-editor
	install -Dm755 bin/lampboard-editor $(DESTDIR)$(PREFIX)/bin/lampboard-editor

mac:
	packaging/macos/build.sh "$(CERTIFICATE)"

install-mac: mac
	-[ ! -x $(MAC_APP)/Contents/MacOS/lampboard ] || $(MAC_APP)/Contents/MacOS/lampboard stop
	rm -rf $(MAC_APP)
	ditto dist/Lampboard.app $(MAC_APP)
	open $(MAC_APP)

clean:
	rm -rf bin build dist
