package linux

// player is one MPRIS music player. The numbers count changes since the Daemon
// started: 0 means "since before then".
type player struct {
	name    string
	playing bool
	started int // when it last started Playing
	changed int // when its status last changed
}

// activePlayer picks the player that Media Control uses: the one that started
// Playing last, or else the one whose status changed last. A tie goes to the
// name that sorts first. It returns "" when there are none.
func activePlayer(players []player) string {
	best := player{}
	for _, p := range players {
		if best.name == "" || beats(p, best) {
			best = p
		}
	}
	return best.name
}

func beats(a, b player) bool {
	switch {
	case a.playing != b.playing:
		return a.playing
	case a.playing && a.started != b.started:
		return a.started > b.started
	case !a.playing && a.changed != b.changed:
		return a.changed > b.changed
	}
	return a.name < b.name
}

// withStatus returns the players with one of them updated or added. count is
// this change's number.
func withStatus(players []player, name string, playing bool, count int) []player {
	out := make([]player, 0, len(players)+1)
	next := player{name: name}
	known := false
	for _, p := range players {
		if p.name == name {
			next, known = p, true
			continue
		}
		out = append(out, p)
	}
	if !known {
		return append(out, player{name: name, playing: playing, started: count, changed: count})
	}
	if next.playing != playing {
		next.changed = count
		if playing {
			next.started = count
		}
		next.playing = playing
	}
	return append(out, next)
}

func without(players []player, name string) []player {
	var out []player
	for _, p := range players {
		if p.name != name {
			out = append(out, p)
		}
	}
	return out
}
