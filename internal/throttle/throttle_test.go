package throttle

import (
	"path/filepath"
	"testing"
	"time"
)

func TestFiveStartsAMinute(t *testing.T) {
	file := filepath.Join(t.TempDir(), "new", "starts.json")
	now := time.Now()
	for i := 0; i < 5; i++ {
		if !Allow(file, now.Add(time.Duration(i)*time.Second)) {
			t.Fatalf("start %d should be allowed", i+1)
		}
	}
	if Allow(file, now.Add(59*time.Second)) {
		t.Fatal("the 6th within 60 seconds should be refused")
	}
	if !Allow(file, now.Add(61*time.Second)) {
		t.Fatal("the first start is over a minute old by now")
	}
}
