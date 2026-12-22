package linux

import (
	"github.com/jezek/xgb/xproto"
)

// The Confirm Window's look, in pixels and 24-bit colors.
const (
	confirmScale  = 3
	confirmMargin = 36
	confirmBack   = 0x101215
	confirmEdge   = 0xF5A524
	confirmInk    = 0xE6E7EA
	glyphWidth    = 6
	glyphHeight   = 13
	glyphAscent   = 11
)

// showConfirm opens the Confirm Window in the middle of the screen. The window
// manager doesn't handle it, so it's above the others and never takes focus.
func (d *display) showConfirm(text string) {
	d.hideConfirm()
	d.mu.Lock()
	defer d.mu.Unlock()
	conn := d.conn
	if conn == nil {
		return
	}
	screen := xproto.Setup(conn).DefaultScreen(conn)
	width := uint16(len(text)*glyphWidth*confirmScale + 2*confirmMargin)
	height := uint16(glyphHeight*confirmScale + 2*confirmMargin)
	x := int16((screen.WidthInPixels - min(width, screen.WidthInPixels)) / 2)
	y := int16((screen.HeightInPixels - min(height, screen.HeightInPixels)) / 2)
	window, err := xproto.NewWindowId(conn)
	if err != nil {
		return
	}
	err = xproto.CreateWindowChecked(conn, screen.RootDepth, window, d.root, x, y, width, height, 3,
		xproto.WindowClassInputOutput, screen.RootVisual,
		xproto.CwBackPixel|xproto.CwBorderPixel|xproto.CwOverrideRedirect|xproto.CwEventMask,
		[]uint32{confirmBack, confirmEdge, 1, xproto.EventMaskExposure}).Check()
	if err != nil {
		return
	}
	d.popup, d.popupText = window, text
	xproto.MapWindow(conn, window)
}

// paintConfirm draws the text. The X server's built-in font is small, so it's
// drawn once off screen and copied pixel by pixel at three times the size.
func (d *display) paintConfirm() {
	d.mu.Lock()
	conn, window, text := d.conn, d.popup, d.popupText
	d.mu.Unlock()
	if conn == nil || window == 0 {
		return
	}
	width, height := uint16(len(text)*glyphWidth), uint16(glyphHeight)
	small, err := xproto.NewPixmapId(conn)
	if err != nil {
		return
	}
	font, err := xproto.NewFontId(conn)
	if err != nil {
		return
	}
	pen, err := xproto.NewGcontextId(conn)
	if err != nil {
		return
	}
	depth := xproto.Setup(conn).DefaultScreen(conn).RootDepth
	xproto.CreatePixmap(conn, depth, small, xproto.Drawable(window), width, height)
	defer xproto.FreePixmap(conn, small)
	if xproto.OpenFontChecked(conn, font, uint16(len("fixed")), "fixed").Check() != nil {
		return
	}
	defer xproto.CloseFont(conn, font)
	xproto.CreateGC(conn, pen, xproto.Drawable(window), xproto.GcForeground|xproto.GcBackground|xproto.GcFont, []uint32{0, 0, uint32(font)})
	defer xproto.FreeGC(conn, pen)
	xproto.PolyFillRectangle(conn, xproto.Drawable(small), pen, []xproto.Rectangle{{Width: width, Height: height}})
	xproto.ChangeGC(conn, pen, xproto.GcForeground, []uint32{confirmInk})
	xproto.ImageText8(conn, byte(len(text)), xproto.Drawable(small), pen, 0, glyphAscent, text)
	image, err := xproto.GetImage(conn, xproto.ImageFormatZPixmap, xproto.Drawable(small), 0, 0, width, height, 0xFFFFFFFF).Reply()
	if err != nil {
		return
	}
	xproto.PolyFillRectangle(conn, xproto.Drawable(window), pen, enlarge(image.Data, int(width), int(height)))
}

// enlarge returns one square for every lit pixel of a picture with rows of equal length.
func enlarge(data []byte, width, height int) []xproto.Rectangle {
	var out []xproto.Rectangle
	row := len(data) / height
	pixel := row / width
	if pixel == 0 {
		return nil
	}
	for y := 0; y < height; y++ {
		for x := 0; x < width; x++ {
			if at := y*row + x*pixel; data[at] == 0 {
				continue
			}
			out = append(out, xproto.Rectangle{
				X: int16(confirmMargin + x*confirmScale), Y: int16(confirmMargin + y*confirmScale), Width: confirmScale, Height: confirmScale,
			})
		}
	}
	return out
}

func (d *display) hideConfirm() {
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.conn != nil && d.popup != 0 {
		xproto.DestroyWindow(d.conn, d.popup)
	}
	d.popup = 0
}
