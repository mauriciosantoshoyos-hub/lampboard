// Package throttle limits how often the Daemon starts, on the Mac, where launchd
// has no limit of its own.
package throttle

import (
	"encoding/json"
	"os"
	"path/filepath"
	"time"
)

const (
	limit  = 5
	window = 60 * time.Second
)

// Next returns the start times to remember, and whether this start is allowed.
// A start that isn't allowed isn't remembered.
func Next(earlier []time.Time, now time.Time) (keep []time.Time, allowed bool) {
	for _, t := range earlier {
		if age := now.Sub(t); age >= 0 && age < window {
			keep = append(keep, t)
		}
	}
	if len(keep) >= limit {
		return keep, false
	}
	return append(keep, now), true
}

// Allow records this start in file, and reports whether it's within the limit. If
// the file can't be used, the start is allowed: not starting at all is worse.
func Allow(file string, now time.Time) bool {
	var earlier []time.Time
	if data, err := os.ReadFile(file); err == nil && json.Unmarshal(data, &earlier) != nil {
		earlier = nil
	}
	keep, allowed := Next(earlier, now)
	if data, err := json.Marshal(keep); err == nil && os.MkdirAll(filepath.Dir(file), 0o700) == nil {
		_ = os.WriteFile(file, data, 0o600) // see above: a failure only loosens the limit
	}
	return allowed
}
