#!/bin/sh
# -*- mode: scheme; coding: utf-8 -*-
# Update Lampboard and start it: get the newest code, install it, and restart the
# Daemon. Run it from anywhere, as ./start.scm.
#
# Guix's own Guile runs it if there's no other one.
here=$(readlink -f -- "$0")
if command -v guile >/dev/null 2>&1; then
  exec guile --no-auto-compile -s "$here" "$@"
fi
exec guix repl -- "$here" "$@"
!#

(use-modules (ice-9 match))

(define (say . words)
  "Print a line at once, so that it's in order with what the programs print."
  (display (string-concatenate words))
  (newline)
  (force-output))

(define (problem status)
  "Return what went wrong according to a program's exit STATUS, or #f if nothing did."
  (match (cons (status:exit-val status) (status:term-sig status))
    ((0 . _) #f)
    ((#f . signal) (string-append "it was stopped by signal " (number->string signal)))
    ((code . _) (string-append "it ended with error " (number->string code)))))

(define (installed? program)
  "Return whether PROGRAM, a name or a full path, can be run."
  (search-path (parse-path (getenv "PATH")) program))

(define (installed-lampboard home)
  "Return the lampboard command that Guix just installed under HOME, or the one on the PATH."
  (let ((new (string-append home "/.guix-profile/bin/lampboard")))
    (if (file-exists? new) new "lampboard")))

(define (steps home)
  "Return each step: what it does, how to get its command, and what to try if it fails.
The command comes from a procedure because the last one is only there after the install."
  `(("Getting the newest code"
     ,(lambda () '("git" "pull" "--ff-only"))
     "Check your connection. If git names files you changed, run git stash, and then this again.")
    ("Installing it"
     ,(lambda () '("guix" "package" "-f" "guix.scm"))
     "The version you had is still installed. The lines above say what couldn't be built.")
    ("Restarting the Daemon"
     ,(lambda () (list (installed-lampboard home) "restart"))
     "The new version is installed. Run lampboard doctor to find out what's wrong.")))

(define (take-step step)
  "Run STEP and return whether it worked. If it didn't, say why and what to do."
  (match step
    ((title command advice)
     (let* ((line (command))
            (program (car line))
            (stop (lambda (why what-to-do)
                    (say "\nStopped at: " title)
                    (say "Command:    " (string-join line " "))
                    (say "Problem:    " why)
                    (say "What to do: " what-to-do)
                    #f)))
       (say "\n==> " title)
       (if (installed? program)
           (match (problem (apply system* line))
             (#f #t)
             (why (stop (string-append why ". Its own message is above.") advice)))
           (stop (string-append program " isn't installed, or isn't on the PATH.")
                 "Install it, and then run this again."))))))

(define (all-worked? steps)
  "Run STEPS in order, up to the first one that fails."
  (match steps
    (() #t)
    ((step . rest) (and (take-step step) (all-worked? rest)))))

(chdir (dirname (car (command-line))))
(if (all-worked? (steps (getenv "HOME")))
    (say "\nDone. If the Editor is open, close it and open it again.")
    (exit 1))
