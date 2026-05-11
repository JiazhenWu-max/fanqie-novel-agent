#!/usr/bin/env bash
# Auto-publish script for Fanqie Novel cron job
# Generates 50 chapters then uploads all 50 to Fanqie.
# Usage: ./scripts/auto-publish.sh <config.yaml>

set -e

CONFIG="${1:-config.yaml}"
PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"

cd "$PROJECT_DIR"
source .venv/bin/activate

export PATH="$PROJECT_DIR/.venv/bin:$PATH"

echo "=== Fanqie Novel Auto-Publish (Batch 50) ==="
echo "Config: $CONFIG"
echo "Time: $(date)"
echo ""

# Phase 1: Generate 50 chapters
fanqie-novel generate --config "$CONFIG" --count 50

echo ""
echo "=== Generation done. Now uploading all chapters... ==="
echo ""

# Phase 2: Upload all chapters that aren't yet published
# We upload the latest 50 chapters
fanqie-novel publish --config "$CONFIG" --count 50

echo ""
echo "=== Auto-publish complete ==="
