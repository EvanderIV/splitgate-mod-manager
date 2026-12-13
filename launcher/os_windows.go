package main

import (
	"errors"
	"os/exec"
	"syscall"
	"unsafe"
)

const (
	createNoWindow = 0x08000000
	virusInfected  = syscall.Errno(225) // ERROR_VIRUS_INFECTED
	virusDeleted   = syscall.Errno(226) // ERROR_VIRUS_DELETED
)

const missingHint = " If you didn't move or delete it, Windows Security may have " +
	"quarantined it: check Virus & threat protection > Protection history."

func showMessage(title, text string) {
	t, _ := syscall.UTF16PtrFromString(text)
	caption, _ := syscall.UTF16PtrFromString(title)
	const iconWarning, setForeground = 0x30, 0x10000
	syscall.NewLazyDLL("user32.dll").NewProc("MessageBoxW").Call(
		0, uintptr(unsafe.Pointer(t)), uintptr(unsafe.Pointer(caption)), iconWarning|setForeground)
}

func hideWindow(cmd *exec.Cmd) {
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true, CreationFlags: createNoWindow}
}

// blocked: Windows Security refused to run the manager.
func blocked(err error) bool {
	var errno syscall.Errno
	return errors.As(err, &errno) && (errno == virusInfected || errno == virusDeleted)
}
