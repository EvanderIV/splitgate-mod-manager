package main

import (
	"os/exec"
)

const missingHint = ""

// showMessage: a desktop dialog if one of the usual tools is installed, else only the log (launcher.log).
func showMessage(title, text string) {
	for _, try := range [][]string{
		{"zenity", "--warning", "--title=" + title, "--text=" + text},
		{"kdialog", "--title", title, "--sorry", text},
		{"notify-send", title, text},
	} {
		if path, err := exec.LookPath(try[0]); err == nil {
			if exec.Command(path, try[1:]...).Run() == nil {
				return
			}
		}
	}
}

func hideWindow(cmd *exec.Cmd) {}

func blocked(err error) bool { return false }
