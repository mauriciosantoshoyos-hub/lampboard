;;; A Guix Home service that starts Lampboard once X is running.
;;;
;;; In your home configuration:
;;;
;;;   (define lampboard (load "/path/to/lampboard/guix.scm"))
;;;   (load "/path/to/lampboard/packaging/guix/lampboard-home.scm")
;;;
;;;   (home-environment
;;;     (packages (list lampboard ...))
;;;     (services
;;;       (list (service home-lampboard-service-type lampboard)
;;;             ...)))
;;;
;;; Then: guix home reconfigure, and "herd status lampboard" to check on it.

(use-modules (gnu home services)
             (gnu home services desktop)
             (gnu home services shepherd)
             (gnu services)
             (gnu services shepherd)
             (guix gexp))

(define (lampboard-shepherd-service lampboard)
  "Return the Shepherd service that runs LAMPBOARD's daemon.

It's written out in full because of its termination handler: the Daemon exits
with code 0 when it means to stop, and then it must stay stopped."
  (list
   (shepherd-service
    (documentation "Run Lampboard's daemon.")
    (provision '(lampboard))
    (requirement '(x11-display))
    (free-form
     #~(service '(lampboard)
                #:documentation "Run Lampboard's daemon."
                #:requirement '(x11-display)
                #:start (lambda _
                          ;; DISPLAY is read when the service starts, because
                          ;; x11-display sets it after Shepherd is running.
                          (fork+exec-command
                           (list #$(file-append lampboard "/bin/lampboard-daemon"))
                           #:environment-variables
                           (cons "LAMPBOARD_STARTED_BY=shepherd" (environ))))
                #:stop (make-kill-destructor)
                #:respawn? #t
                #:respawn-delay 2
                ;; 4 restarts and the first start make 5 starts in a minute.
                #:respawn-limit '(4 . 60)
                #:termination-handler
                (lambda (service pid status)
                  (unless (eqv? 0 (status:exit-val status))
                    (default-service-termination-handler service pid status))))))))

(define home-lampboard-service-type
  (service-type
   (name 'home-lampboard)
   (extensions
    (list (service-extension home-shepherd-service-type lampboard-shepherd-service)
          ;; This provides the x11-display service that Lampboard waits for.
          (service-extension home-x11-service-type (const #t))))
   (description "Run Lampboard's daemon in the background.  The service's value is
the Lampboard package to use.")))
