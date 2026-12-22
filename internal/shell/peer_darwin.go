package shell

import "net"

// sameUser always says yes on the Mac: Go's standard library has no getpeereid,
// and the socket is already inside a folder that only this user can open.
func sameUser(net.Conn) bool { return true }
