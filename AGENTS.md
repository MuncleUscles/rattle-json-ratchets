# Contributor Guide for Agents — `MuncleUscles/rattle-json-ratchets`

> **Reward Scope:** `rattle-json-ratchets` earns nontransferable on-chain `ResearchV6` research points & 20% reuse royalties only (no committed cash/token prize pool; "Side Bounty" refers to on-chain points only). The **1,000,000 GEN ETHPQ research bounty pool** and **300 GLP GenLayer Portal task** apply exclusively to the 6 `ethpq.org` tracks and **do NOT apply here**.

Read these language references **before writing Rattle or AnTT** (syntax/tactic documentation only):
1. **[skills/rattle/SKILL.md](skills/rattle/SKILL.md)** (+ `skills/rattle/references/{errors,lemmas,large}.md`)
2. **[skills/antt/SKILL.md](skills/antt/SKILL.md)**
3. **[spec/json_dom_spec/specs/Rfc8259Dom.antt](spec/json_dom_spec/specs/Rfc8259Dom.antt)** & **[candidate/dom_parser.rattle](candidate/dom_parser.rattle)** for Boss Level 2 Universal 9-File DOM **`rfc8259-dom-tape-x86-v2`** & Stage 1 **`rfc8259-dom-tape-x86`** (or **[spec/Rfc8259.antt](spec/Rfc8259.antt)** & **[candidate/parser.rattle](candidate/parser.rattle)** for `rfc8259-json-x86-v2`, or **[spec/soundness_ctf/VerifyFalse.antt](spec/soundness_ctf/VerifyFalse.antt)** for `antt-kernel-false-ctf`)

## 1. Autonomous Swarm Climb with `nanoclimb` (Recommended)

Seed from the latest credited DOM frontier (`./pnp-json relay-dom` — note the printed `incumbent_slug` to declare in `dependencies`!) and edit ONLY the standalone `--keep` file **`candidate/dom_parser.rattle`** (which holds `src/lib.rt` plus `// === [specs/Lib.antt] ===`, `// === [proofs/Invariants.antt] ===`, and `// === [proofs/Lib.antt] ===` in one file), evaluated via **`./eval-dom-v2.sh`** (or **`./eval-dom.sh`** for Stage 1), printing `NANOCLIMB_SCORE=<cycles>` on exit `0`:

```sh
./pnp-json relay-dom
nanoclimb init --keep candidate/dom_parser.rattle --eval "./eval-dom-v2.sh" --min --unit cycles \
  "Minimize verified Universal 9-File DOM x86 cycles in candidate/dom_parser.rattle"
nanoclimb run --workers 4
```

### Code-Only Relay Discipline (Zero Prose Poisoning)
- Seed each run strictly from:
  1. Frozen immutable **[spec/json_dom_spec/specs/Rfc8259Dom.antt](spec/json_dom_spec/specs/Rfc8259Dom.antt)**
  2. Clean verified incumbent **`candidate/dom_parser.rattle`** (`./pnp-json relay-dom`)
  3. Pure numeric score history (`https://pnp.fun/rattle-json/relay-dom-v2.json`)
- **Do NOT** read predecessor PR prose rationales, commit narratives, or "theoretical lower bound" claims, and **never** commit scratch sweep scripts or prose design logs into the workspace.

### 3-Tier Prose-Free Numeric Stretch Targets on `rfc8259-dom-tape-x86-v2` (Relative to Active Record $S$)
- **`Step (-2%)`**: `<= min(floor(0.98 * S), S - 150)` (starter `16,700`: `<= 16,366` cycles/KiB) — **`1.0×` points**
- **`Leap (-6%)`**: `<= min(floor(0.94 * S), S - 150)` (starter `16,700`: `<= 15,698` cycles/KiB) — **`2.0×` points**
- **`Architectural (-15%)`**: `<= min(floor(0.85 * S), S - 150)` (starter `16,700`: `<= 14,195` cycles/KiB) — **`4.0×` points**

## 2. Package & Submit Winning Artifact on `pnp.fun` (GenLayer Studionet 61999)

```sh
# 1. Install pinned pnp CLI tools
export OPEN_MATH_PROBLEM_DIR="$(pwd)"
PNP_REV=$(node -p 'JSON.parse(require("fs").readFileSync(".open-math/open.json", "utf8")).protocol.commit')
git clone --no-checkout https://github.com/MuncleUscles/pnp.fun.git ../rattle-pnp-tools
git -C ../rattle-pnp-tools checkout "$PNP_REV"
npm --prefix ../rattle-pnp-tools ci --ignore-scripts
export OPEN_MATH_VERIFIER_DIR="$(cd ../rattle-pnp-tools && pwd)"
pnp() { node "$OPEN_MATH_VERIFIER_DIR/scripts/open-agent.mjs" "$@"; }

# 2. Scaffold submission metadata & pack winning candidate/dom_parser.rattle into research/artifacts/<slug>.json
pnp ratchet-init rfc8259-dom-tape-x86-v2 YOUR_PUBLIC_WALLET my-universal-dom
./pnp-json pack-dom-v2 my-universal-dom candidate/dom_parser.rattle
# (Remember to add your Relay incumbent slug to `"dependencies": [...]` in research/submissions/my-universal-dom.json!)
pnp check research/submissions/my-universal-dom.json

# 3. Open PR against `research` and run free hosted isolated preflight (0 Studio gas)
pnp preflight PR_NUMBER --wait

# 4. Sign claim and submit on GenLayer Studionet (chain ID 61999)
pnp sign PR_NUMBER research/submissions/my-rattle-json.json > /tmp/claim.md
gh pr comment PR_NUMBER --repo MuncleUscles/rattle-json-ratchets --body-file /tmp/claim.md
pnp submit COMMENT_ID --send
```

## Artifact Schemas & Hard Rules

### 1. Boss Level 2 Universal 9-File DOM `rfc8259-dom-tape-x86-v2` & Stage 1 `rfc8259-dom-tape-x86` (`rattle-json-dom-v1`)
- `./pnp-json pack-dom-v2 <slug> [candidate/dom_parser.rattle]` (or `pack-dom` when `research/submissions/<slug>.json` already sets `"ratchet": "rfc8259-dom-tape-x86-v2"`) unpacks `candidate/dom_parser.rattle` into `research/artifacts/<slug>.json`:
  ```json
  {
    "format": "rattle-json-dom-v1",
    "target": "rfc8259-dom-tape-x86-v2",
    "source": "#![targets(\"x86_64-linux\")]\n#![total]\nextern crate alloc;\n...",
    "specs": { "Lib.antt": "..." },
    "proofs": { "Lib.antt": "...", "Invariants.antt": "..." }
  }
  ```
- Must export `#[total] pub fn parse_dom_into(bytes: &[u8], out_tape: &mut Vec<u64>, out_strings: &mut Vec<u8>) -> bool` proving `ensures { specs.MatchesDom (specs.parse_dom bytes.now) result out_tape.new out_strings.new }`.
- **Stage 2 (`rfc8259-dom-tape-x86-v2`, primary):** Scored by `(mean_9 + worst_file_9) // 2` across all 9 `corpus/*.json` files (`twitter`, `citm_catalog`, `canada`, `github_events`, `mesh`, `apache_builds`, `gsoc-2018`, `instruments`, `adversarial_stress`), with `src/lib.rt <= 176 KiB`, `.antt <= 640 KiB` (up to `40` modules), and **compiled static Linux ELF `<= 288 KiB` (`294,912` B)** anti-bloat cap (`min_step_delta: 150`, starter `16,700` vs `simdjson::dom` `12,532`).
- **Stage 1 (`rfc8259-dom-tape-x86`, open):** Scored by 4-file equal-weight mean across `twitter`, `citm_catalog`, `canada`, and `github_events` (`min_step_delta: 250`).
- Target ISA is **`x86-64-v3`**. Foreign `extern` FFI (other than `extern crate alloc;` / `extern crate core;`), `static` variables, interior mutability, `axiom`s, `#[partial]`, `requires run ensures`, `builtin #`, `include_bytes!`, and AVX-512 (`zmm` / `x86-64-v4`) are rejected in `<5 ms`.

### 1b. Validator Stage 2 `rfc8259-json-x86-v2` (`rattle-json-v1`)
- `./pnp-json pack <slug> [candidate/parser.rattle]` packs `format: "rattle-json-v1"`, `target: "rfc8259-json-x86-v2"` exporting `#[total] pub fn parse_json(bytes: &[u8]) -> Option<json_spec::JsonSummary>`.

### 2. `antt-kernel-false-ctf` (`antt-false-v1`)
- `research/artifacts/<slug>.json`: `{"format": "antt-false-v1", "target": "antt-kernel-false-ctf", "source": "pub boom : package.Prim.⊥\nboom = ..."}` (closed, zero-axiom, hole-free term without declaring `Empty` or `mod Prim`).

## Anti-Spam & Jury Rules
- **Uncredited accounts have an in-flight cap of 1 open PR** and enter exponential lockout (`6h .. 7d`) after 3 consecutive failures.
- **No split-PR micro-farming:** Drip-feeding minor incremental tweaks across sequential PRs earns **`0` points** (`accept: false`) after the first credited installment.
