//go:build windows

package hotkey

import (
	"runtime"
	"sync"
	"syscall"
	"unsafe"
)

const (
	modAlt  = 0x0001
	modCtrl = 0x0002
	vkP     = 0x50
	wmHotkey = 0x0312
)

var (
	user32           = syscall.NewLazyDLL("user32.dll")
	procRegister     = user32.NewProc("RegisterHotKey")
	procUnregister   = user32.NewProc("UnregisterHotKey")
	procGetMessage   = user32.NewProc("GetMessageW")
	procTranslate    = user32.NewProc("TranslateMessage")
	procDispatch     = user32.NewProc("DispatchMessageW")
)

type msg struct {
	HWnd    uintptr
	Message uint32
	WParam  uintptr
	LParam  uintptr
	Time    uint32
	Pt      struct{ X, Y int32 }
}

var (
	mu       sync.Mutex
	running  bool
	stopCh   chan struct{}
	callback func()
)

// StartCtrlAltP registers Ctrl+Alt+P globally and invokes onTrigger on each press.
func StartCtrlAltP(onTrigger func()) error {
	mu.Lock()
	defer mu.Unlock()
	if running {
		callback = onTrigger
		return nil
	}
	callback = onTrigger
	stopCh = make(chan struct{})
	running = true
	go loop(stopCh)
	return nil
}

func Stop() {
	mu.Lock()
	defer mu.Unlock()
	if !running {
		return
	}
	close(stopCh)
	running = false
}

func loop(stop <-chan struct{}) {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()

	const id = 1
	r1, _, _ := procRegister.Call(0, id, uintptr(modAlt|modCtrl), uintptr(vkP))
	if r1 == 0 {
		return
	}
	defer procUnregister.Call(0, id)

	var m msg
	for {
		select {
		case <-stop:
			return
		default:
		}
		ret, _, _ := procGetMessage.Call(uintptr(unsafe.Pointer(&m)), 0, 0, 0)
		if int32(ret) <= 0 {
			return
		}
		if m.Message == wmHotkey {
			mu.Lock()
			cb := callback
			mu.Unlock()
			if cb != nil {
				cb()
			}
		}
		procTranslate.Call(uintptr(unsafe.Pointer(&m)))
		procDispatch.Call(uintptr(unsafe.Pointer(&m)))
	}
}
