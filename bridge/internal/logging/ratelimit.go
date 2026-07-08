package logging

import (
	"log"
	"sync"
	"time"
)

var rateMu sync.Mutex
var rateLast = make(map[string]time.Time)

// RateLimitedf logs at most once per interval for the same key.
func RateLimitedf(key string, interval time.Duration, format string, args ...interface{}) {
	if interval <= 0 {
		interval = 30 * time.Second
	}
	now := time.Now()
	rateMu.Lock()
	last, ok := rateLast[key]
	if ok && now.Sub(last) < interval {
		rateMu.Unlock()
		return
	}
	rateLast[key] = now
	rateMu.Unlock()
	log.Printf(format, args...)
}
