"""Build with Zig 0.13.0 and the PocketBook 6.5 sysroot."""
import hashlib
import pathlib
import subprocess
import sys
import urllib.request

root = pathlib.Path(__file__).resolve().parent
sdk = root / "sdk"
revision = "dd8de463733a2bc0d53d1214b64734586fac427e"
url = f"https://raw.githubusercontent.com/pocketbook/SDK_6.3.0/{revision}/SDK-B288/usr/arm-obreey-linux-gnueabi/sysroot/"
for line in (root / "sdk.sha256").read_text().splitlines():
    sha, path = line.split()
    dest = sdk / path
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url + path, timeout=60) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != sha:
            raise ValueError(path)
        dest.write_bytes(data)
    if hashlib.sha256(dest.read_bytes()).hexdigest() != sha:
        raise ValueError(path)

zig = sys.argv[1] if len(sys.argv) > 1 else "zig"
obj = root / "inkhub.o"
output = root / "InkHub.app"
subprocess.run([zig, "cc", "-target", "arm-linux-gnueabi", "-mcpu=cortex_a7",
                "-I", sdk / "usr/local/include", "-I", sdk / "usr/include",
                "-O2", "-Wall", "-c", root / "inkhub.c", "-o", obj], check=True)
lib = sdk / "usr/lib"
subprocess.run([zig, "ld.lld", "-m", "armelf_linux_eabi", "--dynamic-linker", "/lib/ld-linux.so.3",
                "-o", output, lib / "crt1.o", lib / "crti.o", obj, sdk / "usr/local/lib/libinkview.so",
                lib / "libcurl.so.4.6.0", sdk / "lib/libpthread-2.23.so", sdk / "lib/libc-2.23.so",
                lib / "libc_nonshared.a", lib / "crtn.o"], check=True)
print(output, hashlib.sha256(output.read_bytes()).hexdigest())
