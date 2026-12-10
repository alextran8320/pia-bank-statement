#!/usr/bin/env bash
# PIA Bank Statement kit - installer / updater (macOS; text-PDF features also work on Linux).
#   curl -fsSL https://raw.githubusercontent.com/alextran8320/pia-bank-statement/main/install.sh | bash
# Idempotent: re-run to update. Installs into ~/.pia-statement-agent (no sudo).
set -euo pipefail
REPO="${PIA_STMT_REPO:-alextran8320/pia-bank-statement}"
REF="${PIA_STMT_REF:-main}"
HOME_DIR="${PIA_STMT_HOME:-$HOME/.pia-statement-agent}"
KIT="$HOME_DIR/kit"; VENV="$HOME_DIR/venv"; BIN="$HOME_DIR/bin"
say() { echo "[pia-stmt] $*" >&2; }
OS="$(uname)"
[ "$OS" = "Darwin" ] || say "note: OCR of printed/flattened PDFs needs macOS; text PDFs work on any OS."

# 1) uv (fetches its own Python if the machine has none)
UV="$(command -v uv || true)"
for c in "$HOME/.local/bin/uv" /opt/homebrew/bin/uv /usr/local/bin/uv "$HOME/.cargo/bin/uv"; do
  [ -z "$UV" ] && [ -x "$c" ] && UV="$c"
done
if [ -z "$UV" ]; then
  say "installing uv (Python manager)..."
  curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh >&2
  UV="$HOME/.local/bin/uv"
fi

# 2) kit source: GitHub tarball, or a local folder (PIA_STMT_SRC) for offline installs
if [ -n "${PIA_STMT_SRC:-}" ]; then
  SRC="$PIA_STMT_SRC"
else
  TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
  say "downloading $REPO@$REF..."
  curl -fsSL "https://codeload.github.com/$REPO/tar.gz/$REF" | tar -xz -C "$TMP"
  SRC="$(ls -d "$TMP"/*/ | head -1)"
fi
mkdir -p "$HOME_DIR"
rm -rf "$KIT.new" && mkdir -p "$KIT.new"
cp -R "$SRC/skills" "$SRC/VERSION" "$KIT.new/"
[ -f "$SRC/assistant/rules.md" ] && mkdir -p "$KIT.new/assistant" && cp "$SRC/assistant/rules.md" "$KIT.new/assistant/"
rm -rf "$KIT" && mv "$KIT.new" "$KIT"

# 3) private Python env
PKGS=(pymupdf openpyxl numpy)
[ "$OS" = "Darwin" ] && PKGS+=(ocrmac)
[ -x "$VENV/bin/python" ] || "$UV" venv -q --python 3.12 "$VENV" >&2
say "installing libraries..."
"$UV" pip install -q --python "$VENV/bin/python" "${PKGS[@]}" >&2

# 4) fixed launcher: ~/.pia-statement-agent/bin/stmt
mkdir -p "$BIN"
cat > "$BIN/stmt" <<LAUNCH
#!/usr/bin/env bash
export PYTHONWARNINGS=ignore
export PYTHONUTF8=1
exec "$VENV/bin/python" "$KIT/skills/pia-bank-statement/scripts/tcb.py" "\$@"
LAUNCH
chmod +x "$BIN/stmt"

# 5) register the skills in PIA Cowork when run from inside it
if [ -n "${AIONUI_HELPER_BIN:-}" ] && [ -x "${AIONUI_HELPER_BIN}" ]; then
  for s in pia-bank-statement pia-statement-feedback; do
    if printf '{"skill_path":"%s"}' "$KIT/skills/$s" | "$AIONUI_HELPER_BIN" config skills import >/dev/null 2>&1; then
      say "skill $s registered in PIA Cowork"
    else
      say "skill $s: could not register automatically (the assistant still works via 'stmt guide')"
    fi
  done
fi
"$BIN/stmt" version
