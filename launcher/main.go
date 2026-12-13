// Splitgate Mods launcher: the small program Steam starts instead of the game.
//
// Steam launch option:  "...\sgmm-launcher.exe" %command%                          (Windows)
//                       WINEDLLOVERRIDES="dwmapi=n,b" "/.../sgmm-launcher" %command%  (Linux, native Steam)
//
// On Linux, Steam runs what comes before %command% on the host (outside its runtime container), so this program
// and the manager run natively; %command% (Proton and the game) is run unchanged. Build: see ../build.py.
//
// It asks the mod manager (wherever it was last run from) to apply the enabled mods, then starts the game with any
// extra command-line switches the manager listed.
// The game ALWAYS starts, even if the manager was moved, deleted or blocked. It holds no mod logic of its own;
// everything it needs to know is written next to it by the manager (launcher.json).
//
// The one safety job it does itself: if the game is no longer patched (a game update) and a mod pak is still
// installed, it removes the pak, because an unpatched game would reject it.
package main

import (
	"context"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"
)

type config struct {
	Manager string   `json:"manager"`  // path of the mod manager exe
	GameDir string   `json:"game_dir"` // folder that contains PortalWars\
	Exe     string   `json:"exe"`      // game exe, relative to GameDir
	Pak     string   `json:"pak"`      // the manager's mod pak, relative to GameDir
	Sites   []int64  `json:"sites"`    // file offsets of the patched bytes
	Patched string   `json:"patched"`  // hex of the bytes found there when patched
	Args    []string `json:"args"`     // extra switches for the game
}

const applyTimeout = 5 * time.Minute

var here string // folder this program lives in

func logf(format string, a ...interface{}) {
	path := filepath.Join(here, "launcher.log")
	if info, err := os.Stat(path); err == nil && info.Size() > 256*1024 {
		os.Remove(path) // never let the log grow without bound
	}
	f, err := os.OpenFile(path, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o644)
	if err != nil {
		return
	}
	defer f.Close()
	fmt.Fprintf(f, "%s %s\r\n", time.Now().Format("2006-01-02 15:04:05"), fmt.Sprintf(format, a...))
}

func messageBox(text string) {
	logf("message: %s", text)
	if os.Getenv("SGMM_LAUNCHER_QUIET") != "" { // used by the tests
		return
	}
	showMessage("Splitgate Mod Manager", text) // messagebox_windows.go / messagebox_linux.go
}

// applyMods runs the manager. It returns a message for the player, or "" if there is nothing to tell them.
func applyMods(c config) string {
	if _, err := os.Stat(c.Manager); err != nil {
		marker := filepath.Join(here, "warned.txt")
		if old, _ := os.ReadFile(marker); string(old) == c.Manager {
			logf("manager still missing: %s", c.Manager)
			return "" // say it once, not on every launch
		}
		os.WriteFile(marker, []byte(c.Manager), 0o644)
		return "The mod manager is no longer at:\n" + c.Manager + "\n\n" +
			"Splitgate will start with your mods as they were last applied.\n\n" +
			"If you moved it, open it once to reconnect." + missingHint
	}
	os.Remove(filepath.Join(here, "warned.txt"))
	ctx, cancel := context.WithTimeout(context.Background(), applyTimeout)
	defer cancel()
	cmd := exec.CommandContext(ctx, c.Manager, "launch", "--")
	hideWindow(cmd) // sysproc_windows.go / sysproc_linux.go
	if err := cmd.Run(); err != nil {
		logf("apply failed: %v", err)
		if blocked(err) {
			return "Windows Security blocked the mod manager, so your mods were not re-applied.\n\n" +
				"If you got it from someone you trust, allow it under Virus & threat protection > Protection history."
		}
	}
	return ""
}

// dropStalePak removes the mod pak if the game exe no longer carries the patch.
func dropStalePak(c config) {
	pak := filepath.Join(c.GameDir, c.Pak)
	want, err := hex.DecodeString(c.Patched)
	if c.GameDir == "" || c.Pak == "" || err != nil || len(want) == 0 || len(c.Sites) == 0 {
		return
	}
	if _, err := os.Stat(pak); err != nil {
		return
	}
	f, err := os.Open(filepath.Join(c.GameDir, c.Exe))
	if err != nil {
		return // cannot tell: leave everything alone
	}
	defer f.Close()
	got := make([]byte, len(want))
	for _, off := range c.Sites {
		n, _ := f.ReadAt(got, off)
		if n != len(want) || string(got) != string(want) {
			if err := os.Remove(pak); err != nil {
				logf("game is not patched but the mod pak could not be removed: %v", err)
			} else {
				logf("game is not patched (updated or verified): removed the mod pak")
			}
			return
		}
	}
}

func readConfig() (config, error) {
	var c config
	data, err := os.ReadFile(filepath.Join(here, "launcher.json"))
	if err == nil {
		err = json.Unmarshal(data, &c)
	}
	return c, err
}

// withExtras adds the switches the command does not already have.
func withExtras(command, extra []string) []string {
	for _, e := range extra {
		present := false
		for _, a := range command {
			present = present || strings.EqualFold(a, e)
		}
		if !present {
			command = append(command, e)
		}
	}
	return command
}

func run(args []string) int {
	if len(args) > 0 && args[0] == "--" {
		args = args[1:]
	}
	message := ""
	c, err := readConfig()
	if err != nil {
		logf("no usable launcher.json: %v", err)
	} else {
		message = applyMods(c)
		if fresh, err := readConfig(); err == nil {
			c = fresh // applying rewrites the settings, so a change made since last time counts for this launch
		}
		dropStalePak(c)
	}
	if len(args) == 0 {
		messageBox("This program starts Splitgate for Steam. Open the Splitgate Mod Manager to change your mods.")
		return 0
	}
	if len(c.Args) > 0 {
		args = withExtras(args, c.Args)
		logf("added to the game: %s", strings.Join(c.Args, " "))
	}
	game := exec.Command(args[0], args[1:]...)
	game.Stdout, game.Stderr = os.Stdout, os.Stderr
	if err := game.Start(); err != nil {
		logf("could not start the game: %v", err)
		messageBox("Splitgate could not be started:\n" + err.Error())
		return 1
	}
	if message != "" { // shown after the game has started, so it never holds the game up
		messageBox(message)
	}
	if err := game.Wait(); err != nil {
		var exit *exec.ExitError
		if errors.As(err, &exit) {
			return exit.ExitCode()
		}
		logf("waiting for the game: %v", err)
		return 1
	}
	return 0
}

func main() {
	self, err := os.Executable()
	if err == nil {
		here = filepath.Dir(self)
	}
	os.Exit(run(os.Args[1:]))
}
