package localserver

// NotifyEvent describes an inbound workspace/file notification.
type NotifyEvent struct {
	Workspace string
	Event     string // bridge-normalized or raw hook name
	FilePath  string
	Hook      string // original Cursor hook e.g. workspaceOpen, beforeReadFile
	Source    string // cursor_live | bridge_sync | bridge_internal
}

// NotifyHandler is called when /v1/notify receives an event.
type NotifyHandler func(ev NotifyEvent)
