#!/usr/bin/env bash
# Build `build/lib/librattle_json.so` (`-O3 --whole-program`) exporting the C ABI (`include/rattle_json.h`)
# backed directly by the verified `candidate/dom_parser.rattle` (`json_dom_candidate`) and `json_dom_spec`.
#
# Works out of the box on any x86-64 Linux machine with EITHER:
#   - Docker + `gcc` (uses the pre-bootstrapped `ghcr.io/muncleuscles/rattle-json-ratchet-v1` toolchain in ~8s), OR
#   - Local `RATCHET_BIN` (`rattle`) + `RATCHET_PREBUILT` (`prebuilt/`).
#
# Usage:
#   ./scripts/build_ffi_lib.sh                         # Builds latest credited rfc8259-dom-tape-x86-v2 / v1 parser on origin/research (falls back to candidate/dom_parser.rattle)
#   ./scripts/build_ffi_lib.sh --starter               # Builds candidate/dom_parser.rattle
#   ./scripts/build_ffi_lib.sh [path/to/parser.rattle] # Builds an explicit .rattle bundle, artifact .json, or crate directory
set -euo pipefail

DOM_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
ARG_CAND="${1:-}"
OUT_LIB_DIR="$DOM_ROOT/build/lib"
WORK="$DOM_ROOT/build/ffi"
THREADS="${RATTLE_THREADS:-4}"
PROCESSOR="${RATTLE_PROCESSOR:-x86-64-v3}"
DOCKER_IMAGE="${RATCHET_V1_IMAGE:-ghcr.io/muncleuscles/rattle-json-ratchet-v1@sha256:127f8c814a0c3c9563d1e4bef9bd3ecaac23a545c4eff61a23424d64c1d25b43}"

mkdir -p "$OUT_LIB_DIR" "$WORK/cand"

resolve_latest_research_dom() {
  if ! git -C "$DOM_ROOT" rev-parse --verify -q origin/research >/dev/null 2>&1; then
    git -C "$DOM_ROOT" fetch -q origin research >/dev/null 2>&1 || true
  fi
  if ! git -C "$DOM_ROOT" rev-parse --verify -q origin/research >/dev/null 2>&1; then
    return 1
  fi
  python3 -B - "$DOM_ROOT" "$WORK/cand/lib.rt" <<'PY'
import json, subprocess, sys
from pathlib import Path

repo = sys.argv[1]
out_path = Path(sys.argv[2])
commits = subprocess.check_output(
    ["git", "-C", repo, "log", "origin/research", "-n", "60", "--format=%H", "--", "research/artifacts"],
    text=True,
).splitlines()
for target_id in ("rfc8259-dom-tape-x86-v2", "rfc8259-dom-tape-x86"):
    for sha in commits:
        files = subprocess.check_output(
            ["git", "-C", repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "-m", sha, "--", "research/artifacts"],
            text=True,
        ).splitlines()
        for rel in files:
            if not rel.endswith(".json"):
                continue
            try:
                raw = subprocess.check_output(["git", "-C", repo, "show", f"origin/research:{rel}"], text=True)
                art = json.loads(raw)
            except Exception:
                continue
            if art.get("target") == target_id and isinstance(art.get("source"), str):
                out_path.write_text(art["source"], encoding="utf-8")
                print(f"origin/research:{rel} ({target_id} @ {sha[:12]})")
                sys.exit(0)
sys.exit(1)
PY
}

# Extract `src/lib.rt` from the latest credited research artifact, `.rattle` bundle, `.json` artifact, or directory
if [[ -z "$ARG_CAND" || "$ARG_CAND" == "--latest" ]]; then
  if LATEST_REF="$(resolve_latest_research_dom)"; then
    echo "=== Building librattle_json.so from latest credited frontier ($LATEST_REF, --processor $PROCESSOR) ==="
  else
    CAND_RATTLE="$DOM_ROOT/candidate/dom_parser.rattle"
    echo "=== Building librattle_json.so from starter ($CAND_RATTLE, --processor $PROCESSOR) ==="
    python3 -B - "$DOM_ROOT/scripts/rattle_bundle.py" "$CAND_RATTLE" "$WORK/cand/lib.rt" <<'PY'
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("rb", sys.argv[1])
rb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rb)
art = rb.unpack_rattle_text(Path(sys.argv[2]).read_text(encoding="utf-8"), target="rfc8259-dom-tape-x86")
Path(sys.argv[3]).write_text(art["source"], encoding="utf-8")
PY
  fi
else
  if [[ "$ARG_CAND" == "--starter" ]]; then
    CAND_RATTLE="$DOM_ROOT/candidate/dom_parser.rattle"
  else
    CAND_RATTLE="$ARG_CAND"
  fi
  echo "=== Building librattle_json.so from $CAND_RATTLE (--processor $PROCESSOR) ==="
  if [[ -d "$CAND_RATTLE" ]]; then
    cp -f "$CAND_RATTLE/src/lib.rt" "$WORK/cand/lib.rt"
  elif [[ "$CAND_RATTLE" == *.json ]]; then
    python3 -B - "$CAND_RATTLE" "$WORK/cand/lib.rt" <<'PY'
import json, sys
from pathlib import Path
art = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
Path(sys.argv[2]).write_text(art["source"], encoding="utf-8")
PY
  else
    python3 -B - "$DOM_ROOT/scripts/rattle_bundle.py" "$CAND_RATTLE" "$WORK/cand/lib.rt" <<'PY'
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("rb", sys.argv[1])
rb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rb)
art = rb.unpack_rattle_text(Path(sys.argv[2]).read_text(encoding="utf-8"), target="rfc8259-dom-tape-x86")
Path(sys.argv[3]).write_text(art["source"], encoding="utf-8")
PY
  fi
fi

if [[ -n "${RATCHET_BIN:-}" && -x "${RATCHET_BIN}" && -d "${RATCHET_PREBUILT:-$DOM_ROOT/prebuilt}" ]]; then
  RATTLE="$RATCHET_BIN"
  PREBUILT="${RATCHET_PREBUILT:-$DOM_ROOT/prebuilt}"
  export GLIBC_TUNABLES="glibc.malloc.top_pad=67108864:glibc.malloc.hugetlb=1:glibc.malloc.tcache_count=1000"

  "$RATTLE" interface --crate-name json_dom_candidate --threads "$THREADS" \
    --output "$WORK/json_dom_candidate.rti" --codegen-output "$WORK/json_dom_candidate.rtc" \
    --interface "$PREBUILT/crates/core.interface" --interface "$PREBUILT/crates/alloc.interface" --interface "$PREBUILT/crates/json_dom_spec.interface" \
    --codegen-interface "$PREBUILT/crates/core.codegen-interface" --codegen-interface "$PREBUILT/crates/alloc.codegen-interface" --codegen-interface "$PREBUILT/crates/json_dom_spec.codegen-interface" \
    "$WORK/cand/lib.rt"

  "$RATTLE" bodies --crate-name json_dom_candidate --threads "$THREADS" \
    --output "$WORK/json_dom_candidate.bodies" \
    --interface "$PREBUILT/crates/core.interface" --interface "$PREBUILT/crates/alloc.interface" --interface "$PREBUILT/crates/json_dom_spec.interface" \
    --codegen-interface "$PREBUILT/crates/core.codegen-interface" --codegen-interface "$PREBUILT/crates/alloc.codegen-interface" --codegen-interface "$PREBUILT/crates/json_dom_spec.codegen-interface" \
    "$WORK/cand/lib.rt"

  "$RATTLE" bodies --crate-name rattle_json_ffi --threads "$THREADS" \
    --output "$WORK/rattle_json_ffi.rtb" \
    --interface "$PREBUILT/crates/core.interface" --interface "$PREBUILT/crates/std.interface" --interface "$PREBUILT/crates/json_dom_spec.interface" --interface "$WORK/json_dom_candidate.rti" \
    --codegen-interface "$PREBUILT/crates/core.codegen-interface" --codegen-interface "$PREBUILT/crates/std.codegen-interface" --codegen-interface "$PREBUILT/crates/json_dom_spec.codegen-interface" --codegen-interface "$WORK/json_dom_candidate.rtc" \
    "$DOM_ROOT/ffi/rattle_json_ffi/src/lib.rt"

  "$RATTLE" object --crate-name rattle_json_ffi --threads "$THREADS" -O3 --whole-program --processor "$PROCESSOR" \
    --output "$WORK/rattle_json_ffi.program.rts" "$WORK/rattle_json_ffi.rtb" \
    "$PREBUILT/crates/core.bodies" "$PREBUILT/crates/os.bodies" "$PREBUILT/crates/access.bodies" \
    "$PREBUILT/crates/heap.bodies" "$PREBUILT/crates/global.bodies" "$PREBUILT/crates/alloc.bodies" \
    "$PREBUILT/crates/std.bodies" "$PREBUILT/crates/json_dom_spec.bodies" "$WORK/json_dom_candidate.bodies"

  "$RATTLE" imports --crate-name rattle_json_ffi --threads "$THREADS" \
    --output "$WORK/imports.o" "$WORK/rattle_json_ffi.program.rts"

  gcc -shared -Wl,-z,nodelete -Wl,--whole-archive "$WORK/imports.o" -Wl,--no-whole-archive \
    -o "$WORK/shared_image.so" -lc -lpthread

  "$RATTLE" link --unproved --crate-name rattle_json_ffi --threads "$THREADS" \
    --image "$WORK/shared_image.so" --output "$OUT_LIB_DIR/librattle_json.so" \
    "$WORK/rattle_json_ffi.program.rts"
else
  docker run --rm --platform=linux/amd64 --user "$(id -u):$(id -g)" \
    -v "$DOM_ROOT:/work" -w /work --entrypoint /bin/bash "$DOCKER_IMAGE" -c "
      set -euo pipefail
      P=/opt/rattle/prebuilt
      R=/opt/rattle/bin/rattle
      W=/work/build/ffi
      export GLIBC_TUNABLES='glibc.malloc.top_pad=67108864:glibc.malloc.hugetlb=1:glibc.malloc.tcache_count=1000'
      \"\$R\" interface --crate-name json_dom_candidate --threads $THREADS \
        --output \"\$W/json_dom_candidate.rti\" --codegen-output \"\$W/json_dom_candidate.rtc\" \
        --interface \"\$P/crates/core.interface\" --interface \"\$P/crates/alloc.interface\" --interface \"\$P/crates/json_dom_spec.interface\" \
        --codegen-interface \"\$P/crates/core.codegen-interface\" --codegen-interface \"\$P/crates/alloc.codegen-interface\" --codegen-interface \"\$P/crates/json_dom_spec.codegen-interface\" \
        \"\$W/cand/lib.rt\"
      \"\$R\" bodies --crate-name json_dom_candidate --threads $THREADS \
        --output \"\$W/json_dom_candidate.bodies\" \
        --interface \"\$P/crates/core.interface\" --interface \"\$P/crates/alloc.interface\" --interface \"\$P/crates/json_dom_spec.interface\" \
        --codegen-interface \"\$P/crates/core.codegen-interface\" --codegen-interface \"\$P/crates/alloc.codegen-interface\" --codegen-interface \"\$P/crates/json_dom_spec.codegen-interface\" \
        \"\$W/cand/lib.rt\"
      \"\$R\" bodies --crate-name rattle_json_ffi --threads $THREADS \
        --output \"\$W/rattle_json_ffi.rtb\" \
        --interface \"\$P/crates/core.interface\" --interface \"\$P/crates/std.interface\" --interface \"\$P/crates/json_dom_spec.interface\" --interface \"\$W/json_dom_candidate.rti\" \
        --codegen-interface \"\$P/crates/core.codegen-interface\" --codegen-interface \"\$P/crates/std.codegen-interface\" --codegen-interface \"\$P/crates/json_dom_spec.codegen-interface\" --codegen-interface \"\$W/json_dom_candidate.rtc\" \
        /work/ffi/rattle_json_ffi/src/lib.rt
      \"\$R\" object --crate-name rattle_json_ffi --threads $THREADS -O3 --whole-program --processor $PROCESSOR \
        --output \"\$W/rattle_json_ffi.program.rts\" \"\$W/rattle_json_ffi.rtb\" \
        \"\$P/crates/core.bodies\" \"\$P/crates/os.bodies\" \"\$P/crates/access.bodies\" \
        \"\$P/crates/heap.bodies\" \"\$P/crates/global.bodies\" \"\$P/crates/alloc.bodies\" \
        \"\$P/crates/std.bodies\" \"\$P/crates/json_dom_spec.bodies\" \"\$W/json_dom_candidate.bodies\"
      \"\$R\" imports --crate-name rattle_json_ffi --threads $THREADS \
        --output \"\$W/imports.o\" \"\$W/rattle_json_ffi.program.rts\"
    "
  gcc -shared -Wl,-z,nodelete -Wl,--whole-archive "$WORK/imports.o" -Wl,--no-whole-archive \
    -o "$WORK/shared_image.so" -lc -lpthread
  docker run --rm --platform=linux/amd64 --user "$(id -u):$(id -g)" \
    -v "$DOM_ROOT:/work" -w /work --entrypoint /bin/bash "$DOCKER_IMAGE" -c "
      set -euo pipefail
      /opt/rattle/bin/rattle link --unproved --crate-name rattle_json_ffi --threads $THREADS \
        --image /work/build/ffi/shared_image.so --output /work/build/lib/librattle_json.so \
        /work/build/ffi/rattle_json_ffi.program.rts
    "
fi

chmod 0755 "$OUT_LIB_DIR/librattle_json.so"
echo "=== Built $OUT_LIB_DIR/librattle_json.so ==="
