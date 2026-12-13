// sgmm-oodle-wine.exe: decompresses Oodle blocks with a Windows oo2core_*_win64.dll, for the Linux manager (run under
// Wine). A fallback since the built-in decoder (../oodle-native/) replaced it.
//
//	wine sgmm-oodle-wine.exe Z:\path\to\oo2core_9_win64.dll
//
// Protocol on stdin/stdout, all integers little-endian uint32, repeated until stdin closes:
//
//	request:  compressed size, decompressed size, compressed bytes
//	answer:   bytes produced (0xFFFFFFFF on failure), then that many bytes
//
// One process decodes every block (a bank is ~1,400 of them), so Wine starts once. Built with GOOS=windows; no cgo.
package main

import (
	"bufio"
	"encoding/binary"
	"fmt"
	"io"
	"os"
	"syscall"
	"unsafe"
)

const maxBlock = 64 << 20 // far above the 64 KiB blocks UE uses: refuse nonsense sizes

func main() {
	if len(os.Args) != 2 {
		fmt.Fprintln(os.Stderr, "usage: sgmm-oodle-wine.exe <oo2core dll>")
		os.Exit(2)
	}
	dll, err := syscall.LoadDLL(os.Args[1])
	if err != nil {
		fmt.Fprintln(os.Stderr, "load:", err)
		os.Exit(3)
	}
	proc, err := dll.FindProc("OodleLZ_Decompress")
	if err != nil {
		fmt.Fprintln(os.Stderr, "OodleLZ_Decompress:", err)
		os.Exit(3)
	}
	in, out := bufio.NewReaderSize(os.Stdin, 1<<20), bufio.NewWriterSize(os.Stdout, 1<<20)
	var head [8]byte
	for {
		if _, err := io.ReadFull(in, head[:]); err != nil {
			out.Flush()
			return // stdin closed: done
		}
		csize, usize := binary.LittleEndian.Uint32(head[:4]), binary.LittleEndian.Uint32(head[4:])
		if csize == 0 || usize == 0 || csize > maxBlock || usize > maxBlock {
			fmt.Fprintln(os.Stderr, "bad sizes", csize, usize)
			os.Exit(4)
		}
		src, dst := make([]byte, csize), make([]byte, usize)
		if _, err := io.ReadFull(in, src); err != nil {
			os.Exit(4)
		}
		// OodleLZ_Decompress(comp, compLen, raw, rawLen, fuzzSafe=1, checkCRC=0, verbosity=0, decBufBase, decBufSize,
		//                    fpCallback, callbackUserData, decoderMemory, decoderMemorySize, threadPhase=3)
		n, _, _ := proc.Call(uintptr(unsafe.Pointer(&src[0])), uintptr(csize), uintptr(unsafe.Pointer(&dst[0])),
			uintptr(usize), 1, 0, 0, 0, 0, 0, 0, 0, 0, 3)
		var answer [4]byte
		if int64(n) != int64(usize) {
			binary.LittleEndian.PutUint32(answer[:], 0xFFFFFFFF)
			out.Write(answer[:])
			out.Flush()
			continue
		}
		binary.LittleEndian.PutUint32(answer[:], usize)
		out.Write(answer[:])
		out.Write(dst)
		out.Flush()
	}
}
