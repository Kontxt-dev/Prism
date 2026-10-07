package rtmp

import "testing"

// TestABCheckCodecDoesNotPanicOnUnexpectedType verifies that getAudioCodec
// and getVideoCodec degrade gracefully (returning "Unknown" instead of
// panicking) when handed a codec value from stream metadata that is
// neither a float64 (the normal AMF number case) nor a string.
func TestABCheckCodecDoesNotPanicOnUnexpectedType(t *testing.T) {
	t.Run("audio codec with bool value does not panic", func(t *testing.T) {
		got := getAudioCodec(true)
		if got != unknownString {
			t.Errorf("getAudioCodec(true) = %q, want %q", got, unknownString)
		}
	})

	t.Run("video codec with map value does not panic", func(t *testing.T) {
		got := getVideoCodec(map[string]interface{}{"foo": "bar"})
		if got != unknownString {
			t.Errorf("getVideoCodec(map) = %q, want %q", got, unknownString)
		}
	})

	t.Run("audio codec with slice value does not panic", func(t *testing.T) {
		got := getAudioCodec([]interface{}{1, 2, 3})
		if got != unknownString {
			t.Errorf("getAudioCodec(slice) = %q, want %q", got, unknownString)
		}
	})

	// Regressions: existing numeric and string handling must still work.
	t.Run("regression: numeric AAC audio codec", func(t *testing.T) {
		if got := getAudioCodec(float64(10)); got != "AAC" {
			t.Errorf("getAudioCodec(10) = %q, want AAC", got)
		}
	})

	t.Run("regression: numeric H.264 video codec", func(t *testing.T) {
		if got := getVideoCodec(float64(7)); got != "H.264" {
			t.Errorf("getVideoCodec(7) = %q, want H.264", got)
		}
	})

	t.Run("regression: nil audio codec means no audio", func(t *testing.T) {
		if got := getAudioCodec(nil); got != "No audio" {
			t.Errorf("getAudioCodec(nil) = %q, want %q", got, "No audio")
		}
	})

	t.Run("regression: string codec value passes through", func(t *testing.T) {
		if got := getAudioCodec("mp4a.40.2"); got != "mp4a.40.2" {
			t.Errorf("getAudioCodec(string) = %q, want passthrough", got)
		}
	})
}
