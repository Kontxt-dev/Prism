package localserver

// NotifyEvent describes an inbound workspace notification.
type NotifyEvent struct {
	Workspace string
	Event     string
	Source    string // sync-workspace | ui_sync | web_sync | mcp_sync
}

// NotifyHandler is called when /v1/notify receives an event.
type NotifyHandler func(ev NotifyEvent)
