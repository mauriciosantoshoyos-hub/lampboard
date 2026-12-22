//go:build darwin

package darwin

// These functions are called from the Mac's own threads. Each one copies what it
// was given and returns at once.

/*
#include <stdbool.h>
*/
import "C"

import (
	"unsafe"

	"lampboard/internal/config"
	"lampboard/internal/core"
	"lampboard/internal/platform"
)

//export goFocus
func goFocus(bundle *C.char, process C.int) {
	id := C.GoString(bundle)
	focus := core.Focus{Window: uint32(process), Editor: id == editorBundle}
	if !focus.Editor {
		focus.App = config.AppID(id)
	}
	callbacks().Post(focus)
}

//export goSleep
func goSleep(starting C.bool) {
	if starting {
		callbacks().Post(core.Sleeping{})
		return
	}
	callbacks().Post(core.Waking{})
}

//export goLock
func goLock(locked C.bool) { callbacks().Post(core.Lock{Locked: bool(locked)}) }

//export goTray
func goTray(item C.int) { callbacks().Tray(platform.TrayItem(item)) }

//export goNoticeClicked
func goNoticeClicked() { callbacks().Post(core.NoticeClicked{}) }

//export goNotifications
func goNotifications(answer *C.char) {
	callbacks().Post(core.NotificationsChanged{Answer: C.GoString(answer)})
}

//export goNotifyFailed
func goNotifyFailed() {
	callbacks().Log(core.Log{Level: "warn", Event: "notification.failed", Text: "A notification couldn't be shown",
		Fields: []core.LogField{{Name: "reason", Value: "service_failed"}}})
}

//export goPlugged
func goPlugged(matches C.int) { callbacks().Plugged(int(matches)) }

//export goPulled
func goPulled() { callbacks().Pulled() }

//export goBytes
func goBytes(data unsafe.Pointer, length C.int) { callbacks().Bytes(C.GoBytes(data, length)) }
