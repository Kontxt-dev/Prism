//go:build darwin

package hotkey

/*
#cgo LDFLAGS: -framework Carbon -framework CoreFoundation
#include <Carbon/Carbon.h>
#include <stdint.h>

extern void goPrismHotkeyFired(void);

static EventHotKeyRef gHotKeyRef = NULL;
static EventHandlerRef gHandlerRef = NULL;

static OSStatus prismHotKeyHandler(EventHandlerCallRef next, EventRef event, void *userData) {
    (void)next;
    (void)event;
    (void)userData;
    goPrismHotkeyFired();
    return noErr;
}

// prism_hotkey_start registers Control+Option+P (macOS equivalent of Ctrl+Alt+P).
// Returns 0 on success, or a non-zero OSStatus on failure.
int prism_hotkey_start(void) {
    if (gHotKeyRef != NULL) {
        return 0;
    }

    EventTypeSpec spec;
    spec.eventClass = kEventClassKeyboard;
    spec.eventKind = kEventHotKeyPressed;

    OSStatus err = InstallEventHandler(
        GetApplicationEventTarget(),
        NewEventHandlerUPP(prismHotKeyHandler),
        1,
        &spec,
        NULL,
        &gHandlerRef);
    if (err != noErr) {
        gHandlerRef = NULL;
        return (int)err;
    }

    EventHotKeyID hotKeyID;
    hotKeyID.signature = 'PRSM';
    hotKeyID.id = 1;

    // kVK_ANSI_P = 0x23; controlKey|optionKey == Ctrl+Alt on Mac
    err = RegisterEventHotKey(
        0x23,
        controlKey | optionKey,
        hotKeyID,
        GetApplicationEventTarget(),
        0,
        &gHotKeyRef);
    if (err != noErr) {
        if (gHandlerRef != NULL) {
            RemoveEventHandler(gHandlerRef);
            gHandlerRef = NULL;
        }
        gHotKeyRef = NULL;
        return (int)err;
    }
    return 0;
}

void prism_hotkey_stop(void) {
    if (gHotKeyRef != NULL) {
        UnregisterEventHotKey(gHotKeyRef);
        gHotKeyRef = NULL;
    }
    if (gHandlerRef != NULL) {
        RemoveEventHandler(gHandlerRef);
        gHandlerRef = NULL;
    }
}
*/
import "C"
import (
	"fmt"
	"sync"
)

var (
	mu       sync.Mutex
	running  bool
	callback func()
)

//export goPrismHotkeyFired
func goPrismHotkeyFired() {
	mu.Lock()
	cb := callback
	mu.Unlock()
	if cb != nil {
		cb()
	}
}

// StartCtrlAltP registers Control+Option+P globally (same chord as Ctrl+Alt+P on Windows).
func StartCtrlAltP(onTrigger func()) error {
	mu.Lock()
	defer mu.Unlock()
	callback = onTrigger
	if running {
		return nil
	}
	if rc := C.prism_hotkey_start(); rc != 0 {
		return fmt.Errorf("register macOS hotkey Control+Option+P failed (osstatus=%d)", int(rc))
	}
	running = true
	return nil
}

func Stop() {
	mu.Lock()
	defer mu.Unlock()
	if !running {
		return
	}
	C.prism_hotkey_stop()
	running = false
	callback = nil
}
