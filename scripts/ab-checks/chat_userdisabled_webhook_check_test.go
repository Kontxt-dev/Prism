package chat

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"
	"time"

	"github.com/owncast/owncast/models"
	"github.com/owncast/owncast/persistence/configrepository"
	"github.com/owncast/owncast/services/webhooks"
)

// fakeUserDisabledConfigRepo overrides only GetServerURL; every other
// ConfigRepository method is inherited from the embedded (nil) interface.
type fakeUserDisabledConfigRepo struct {
	configrepository.ConfigRepository
}

func (fakeUserDisabledConfigRepo) GetServerURL() string { return "" }

// fakeUserDisabledWebhookRepo is an in-memory WebhookRepository stub so the
// test never touches the real (cgo/sqlite) datastore. It returns a single
// registered webhook, pointed at a local test server, for every event type
// (the test cares whether the right *number* of requests arrive, not which
// event types were filtered).
type fakeUserDisabledWebhookRepo struct {
	url string
}

func (f *fakeUserDisabledWebhookRepo) InsertWebhook(url string, events []models.EventType, secret string) (int, error) {
	return 1, nil
}
func (f *fakeUserDisabledWebhookRepo) DeleteWebhook(id int) error { return nil }
func (f *fakeUserDisabledWebhookRepo) GetWebhooksForEvent(event models.EventType) []models.Webhook {
	if event != models.UserDisabled {
		return nil
	}
	return []models.Webhook{{ID: 1, URL: f.url}}
}
func (f *fakeUserDisabledWebhookRepo) GetWebhooks() ([]models.Webhook, error) { return nil, nil }
func (f *fakeUserDisabledWebhookRepo) SetWebhookAsUsed(webhook models.Webhook) error {
	return nil
}
func (f *fakeUserDisabledWebhookRepo) GetWebhookSecretByID(id int) (string, error) {
	return "secret", nil
}

// TestABCheckDisconnectClientsFiresUserDisabledWebhookOncePerUser verifies
// that forcibly disconnecting chat clients (as happens when a moderator
// bans or removes a viewer) notifies external webhook subscribers via a new
// USER_DISABLED-style event, and that a user with several simultaneous
// connections (multiple open tabs) only triggers that notification once,
// not once per connection.
func TestABCheckDisconnectClientsFiresUserDisabledWebhookOncePerUser(t *testing.T) {
	var mu sync.Mutex
	receivedBodies := make([]map[string]interface{}, 0)

	svr := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var body map[string]interface{}
		_ = json.NewDecoder(r.Body).Decode(&body)
		mu.Lock()
		receivedBodies = append(receivedBodies, body)
		mu.Unlock()
	}))
	defer svr.Close()

	repo := &fakeUserDisabledWebhookRepo{url: svr.URL}
	whSvc := webhooks.New(webhooks.Deps{
		GetStatus:         func() models.Status { return models.Status{Online: true} },
		ConfigRepository:  fakeUserDisabledConfigRepo{},
		WebhookRepository: repo,
	})
	whSvc.Start()

	chatSvc := New(Deps{
		Webhooks:  whSvc,
		GetStatus: func() models.Status { return models.Status{Online: true} },
	})

	// Two connections (tabs) belonging to the same banned/removed user, plus
	// one connection for a different user.
	userAConn1 := &Client{User: &models.User{ID: "user-a", DisplayName: "A"}, Id: 1, send: make(chan []byte, 8)}
	userAConn2 := &Client{User: &models.User{ID: "user-a", DisplayName: "A"}, Id: 2, send: make(chan []byte, 8)}
	userBConn1 := &Client{User: &models.User{ID: "user-b", DisplayName: "B"}, Id: 3, send: make(chan []byte, 8)}

	chatSvc.DisconnectClients([]*Client{userAConn1, userAConn2, userBConn1})

	deadline := time.Now().Add(3 * time.Second)
	for time.Now().Before(deadline) {
		mu.Lock()
		count := len(receivedBodies)
		mu.Unlock()
		if count >= 2 {
			break
		}
		time.Sleep(10 * time.Millisecond)
	}

	mu.Lock()
	defer mu.Unlock()

	if len(receivedBodies) != 2 {
		t.Fatalf("expected exactly 2 USER_DISABLED webhook deliveries (one per distinct removed user), got %d: %+v", len(receivedBodies), receivedBodies)
	}

	seenUserIDs := map[string]bool{}
	for _, body := range receivedBodies {
		if body["type"] != string(models.UserDisabled) {
			t.Fatalf("expected event type %q, got %v", models.UserDisabled, body["type"])
		}
		eventData, ok := body["eventData"].(map[string]interface{})
		if !ok {
			t.Fatalf("expected eventData object, got %v", body["eventData"])
		}
		user, ok := eventData["user"].(map[string]interface{})
		if !ok {
			t.Fatalf("expected eventData.user object, got %v", eventData["user"])
		}
		id, _ := user["id"].(string)
		seenUserIDs[id] = true
	}

	if !seenUserIDs["user-a"] || !seenUserIDs["user-b"] {
		t.Fatalf("expected notifications for both user-a and user-b, got %+v", seenUserIDs)
	}
}
