;;; Lampboard for Guix.
;;;
;;;   guix build -f guix.scm            build it
;;;   guix shell -D -f guix.scm         a shell with everything needed to work on it
;;;   guix package -f guix.scm          install it
;;;
;;; packaging/guix/lampboard-home.scm holds the Guix Home service.

(use-modules ((gnu packages golang-xyz) #:select (go-github-com-godbus-dbus-v5))
             ((gnu packages linux) #:select (alsa-lib))
             (gnu packages pkg-config)
             ((gnu packages python) #:select (python))
             ((gnu packages python-xyz) #:select (python-xlib))
             ((gnu packages qt) #:select (python-pyside-6 qtbase))
             (guix build-system go)
             (guix gexp)
             (guix git-download)
             (guix packages)
             ((guix licenses) #:prefix license:))

(define %source-dir (dirname (current-filename)))

(define (source-file? file stat)
  "Say whether FILE belongs in the build. In a git checkout that's what git
tracks. Without git, build output and caches are left out."
  (let ((name (basename file)))
    (not (or (member name '("bin" "build" "dist" "__pycache__" ".git" ".mypy_cache"
                            ".pytest_cache" ".ruff_cache" ".hypothesis"))
             (string-suffix? ".pyc" name)))))

;; Guix doesn't have this one.
(define go-github-com-jezek-xgb
  (package
    (name "go-github-com-jezek-xgb")
    (version "1.1.1")
    (source (origin
              (method git-fetch)
              (uri (git-reference
                    (url "https://github.com/jezek/xgb")
                    (commit (string-append "v" version))))
              (file-name (git-file-name name version))
              (sha256
               (base32 "0dhhrybxs1sapxz19hb39igackv69j55bzpx75afbkcx3mdwfdif"))))
    (build-system go-build-system)
    (arguments
     (list #:import-path "github.com/jezek/xgb"
           #:tests? #f))                ;they need an X server
    (home-page "https://github.com/jezek/xgb")
    (synopsis "X protocol library for Go")
    (description "XGB is the X Go Binding, a low-level library for talking to
an X server.")
    (license license:bsd-3)))

(define-public lampboard
  (package
    (name "lampboard")
    (version "0.2.0")
    (source (local-file %source-dir "lampboard-checkout"
                        #:recursive? #t
                        #:select? (or (git-predicate %source-dir) source-file?)))
    (build-system go-build-system)
    (arguments
     (list
      #:import-path "lampboard"
      #:install-source? #f
      #:phases
      #~(modify-phases %standard-phases
          (replace 'build
            (lambda _
              (invoke "go" "install" "-v" "-ldflags=-s -w" "lampboard/cmd/...")))
          (replace 'check
            (lambda* (#:key tests? #:allow-other-keys)
              (when tests?
                ;; The rest need an X server, a message bus or a network of
                ;; processes, which the build container doesn't have.
                (apply invoke "go" "test"
                       (map (lambda (name) (string-append "lampboard/internal/" name))
                            '("config" "core" "desktop" "keys" "link" "logs" "midi"
                              "paths" "throttle"))))))
          (add-after 'install 'install-editor
            (lambda* (#:key inputs #:allow-other-keys)
              (let* ((share (string-append #$output "/share"))
                     (data (string-append share "/lampboard"))
                     (editor (string-append #$output "/bin/lampboard-editor"))
                     (libraries (cons (string-append data "/editor")
                                      (string-split (getenv "GUIX_PYTHONPATH") #\:))))
                (with-directory-excursion "src/lampboard"
                  (copy-recursively "editor/lampboard_editor"
                                    (string-append data "/editor/lampboard_editor"))
                  (copy-recursively "shared/schema" (string-append data "/shared/schema"))
                  (copy-recursively "shared/data" (string-append data "/shared/data"))
                  (install-file "packaging/linux/lampboard-editor.desktop"
                                (string-append share "/applications"))
                  (install-file "packaging/linux/lampboard.svg"
                                (string-append share "/icons/hicolor/scalable/apps"))
                  (install-file "LICENSE" (string-append share "/doc/lampboard")))
                ;; A launcher, not wrap-program: Guix's Python ignores folders in
                ;; GUIX_PYTHONPATH that aren't a site-packages, and variables set
                ;; by a wrapper would reach the Daemon and every app it opens.
                (call-with-output-file editor
                  (lambda (port)
                    (for-each
                     (lambda (line) (display line port) (newline port))
                     (list
                      (string-append "#!" (search-input-file inputs "/bin/python3"))
                      "import os"
                      "import sys"
                      (string-append "sys.path[:0] = '"
                                     (string-join libraries ":") "'.split(':')")
                      (string-append "os.environ['LAMPBOARD_SHARED'] = '" data "/shared'")
                      "from PySide6.QtCore import QCoreApplication"
                      (string-append "QCoreApplication.addLibraryPath('"
                                     #$(this-package-input "qtbase") "/lib/qt6/plugins')")
                      "from lampboard_editor.app import main"
                      "sys.exit(main())"))))
                (chmod editor #o755))))
          (add-after 'install-editor 'check-editor
            (lambda* (#:key tests? #:allow-other-keys)
              (when tests?
                ;; This loads every part of the Editor, so a missing one stops
                ;; the build. The user's own Python settings can't help it here.
                (unsetenv "GUIX_PYTHONPATH")
                (invoke (string-append #$output "/bin/lampboard-editor") "--version")))))))
    (native-inputs (list pkg-config))
    (inputs
     (list alsa-lib
           go-github-com-godbus-dbus-v5
           go-github-com-jezek-xgb
           python
           python-pyside-6
           python-xlib
           qtbase))
    (home-page #f)                     ;fill this in once the source has a public home
    (synopsis "Launcher and shortcut deck for the Akai APC mini mk2")
    (description
     "Lampboard turns the Akai APC mini mk2 MIDI controller into a launcher and
shortcut deck.  Press a pad to open an application, send a shortcut or control
music, and move a fader to change the volume or scroll.  A graphical editor sets
up what each control does, by pressing the real one.")
    (license license:gpl3+)))

lampboard
