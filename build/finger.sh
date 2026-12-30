#!/usr/bin/env bash
# Compile the library for fingerprint readers (src/finger) in a closed place of its own, run its tests without a network, and leave it in
# .work/finger. Done again only when the patch or this file has changed.
source "$(dirname "$0")/lib.sh"
D="$WORK/finger"; TAG=v1.94.100; COMMIT=80a4b5ec612892c5c056c48dddaa561452cf37ec; REPO=https://gitlab.freedesktop.org/libfprint/libfprint.git
SUM="$(cat "$ROOT/src/finger/secure-connection.patch" "$0" | sha256sum | cut -c1-32)"
[ -s "$D/libfprint-2.so.2" ] && [ -s "$D/ashref-finger.hwdb" ] && [ "$(cat "$D/SUM" 2>/dev/null)" = "$SUM" ] && exit 0
mkdir -p "$D"; rm -f "$D/libfprint-2.so.2" "$D/ashref-finger.hwdb" "$D/SUM"
if [ ! -s "$D/root.tar" ]; then
  log "a place with a compiler for the fingerprint library"; export TMPDIR="$WORK/tmp"
  ns perl "$TC/usr/bin/mmdebstrap" --mode=root --variant=minbase --format=tar --architectures=amd64 --keyring="$TC/usr/share/keyrings/debian-archive-keyring.gpg" \
    --include=meson,ninja-build,gcc,g++,pkgconf,libglib2.0-dev,libgusb-dev,libgudev-1.0-dev,libssl-dev,libpixman-1-dev,libcairo2-dev,gobject-introspection,libgirepository1.0-dev,systemd-dev,libudev-dev,udev,umockdev,libumockdev-dev,gir1.2-umockdev-1.0,python3-gi,python3-cairo,python3-gi-cairo,gir1.2-gusb-1.0 \
    --aptopt='Apt::Install-Recommends "false"' --aptopt='APT::Sandbox::User "root"' "$SUITE" "$D/root.tar.part" \
    "deb $MIRROR $SUITE main" "deb $MIRROR $SUITE-updates main" "deb http://security.debian.org/debian-security $SUITE-security main"
  mv "$D/root.tar.part" "$D/root.tar"
fi
if [ "$(git -C "$D/source" rev-parse "$TAG^{commit}" 2>/dev/null)" != "$COMMIT" ]; then
  rm -rf "$D/source"; git clone -q --depth 1 --branch "$TAG" -c advice.detachedHead=false "$REPO" "$D/source"
  [ "$(git -C "$D/source" rev-parse HEAD)" = "$COMMIT" ] || die "the source of the fingerprint library is not the expected one"
fi
export WORK ROOT D TAG; log "compiling the fingerprint library"
ns bash -c 'source "$ROOT/build/lib.sh"; R="$WORK/fingerroot"; trap "remove_tree \"$R\"" EXIT; remove_tree "$R"; mkdir -p "$R"
  tar -xf "$D/root.tar" -C "$R" --numeric-owner --exclude="./dev/*"; mkdir -p "$R/dev" "$R/root/source"
  git -c safe.directory="*" -C "$D/source" archive "$TAG" | tar -x -C "$R/root/source"
  (cd "$R/root/source" && git -c core.hooksPath=/dev/null init -q . && git apply --whitespace=nowarn "$ROOT/src/finger/secure-connection.patch" && rm -rf .git)
  in_root "$R" unshare -n sh -ec "cd /root/source
    export CFLAGS=\"-O2 -fstack-protector-strong -fstack-clash-protection -D_FORTIFY_SOURCE=2 -fcf-protection -Wformat -Werror=format-security\" LDFLAGS=\"-Wl,-z,relro -Wl,-z,now\"
    { meson setup b --prefix=/usr --libdir=lib --buildtype=plain -Ddrivers=all -Dudev_hwdb=enabled -Dudev_rules=enabled -Ddoc=false -Dinstalled-tests=false -Dgtk-examples=false && ninja -C b; } > /root/build.log 2>&1 || { tail -40 /root/build.log; exit 1; }
    meson test -C b --no-rebuild -j4 --print-errorlogs > /root/test.log 2>&1 || { grep -E \" FAIL |TIMEOUT|^Fail\" /root/test.log; exit 1; }
    grep -E \"^Ok\" /root/test.log; b/libfprint/fprint-list-udev-hwdb > /root/ashref-finger.hwdb; strip --strip-unneeded -o /root/libfprint-2.so.2 b/libfprint/libfprint-2.so.2.0.0"
  cp "$R/root/libfprint-2.so.2" "$R/root/ashref-finger.hwdb" "$D/"; cp "$R/root/source/COPYING" "$D/COPYING"'
[ -s "$D/libfprint-2.so.2" ] || die "the fingerprint library was not built"
echo "$SUM" > "$D/SUM"; log "fingerprint library: $(du -h "$D/libfprint-2.so.2" | cut -f1)"
