package utils

import "testing"

// TestABCheckPlayerUARecognizesRokuAndChromecast verifies that
// IsUserAgentAPlayer recognizes Roku and Chromecast (CrKey) user agents as
// media players, so those viewers are counted as player connections rather
// than page views, while leaving existing behavior intact.
func TestABCheckPlayerUARecognizesRokuAndChromecast(t *testing.T) {
	cases := []struct {
		name string
		ua   string
		want bool
	}{
		{"Roku device", "Roku/DVP-9.10 (519.10E04111A)", true},
		{"Roku lowercase variant", "roku/dvp-13.1", true},
		{"Chromecast CrKey", "CrKey/1.56.500000", true},
		{"Chromecast lowercase variant", "Mozilla/5.0 crkey", true},

		// Regressions: previously supported players must still match.
		{"regression: mpv", "mpv 0.35.0", true},
		{"regression: vlc", "VLC/3.0.18 LibVLC/3.0.18", true},
		{"regression: AppleCoreMedia", "AppleCoreMedia/1.0.0.20G75", true},

		// Non-players must remain unrecognized.
		{"regular desktop browser", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0 Safari/537.36", false},
		{"empty user agent", "", false},
	}

	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			if got := IsUserAgentAPlayer(c.ua); got != c.want {
				t.Errorf("IsUserAgentAPlayer(%q) = %v, want %v", c.ua, got, c.want)
			}
		})
	}
}
