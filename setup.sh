#!/usr/bin/env bash
set -e

cd "$(dirname "$0")"

echo ""
echo "═══════════════════════════════════════════"
echo "  Fantasy Baseball Research — Setup"
echo "═══════════════════════════════════════════"
echo ""

# Create virtual environment
if [ ! -d "venv" ]; then
  echo "▶ Creating Python virtual environment..."
  python3 -m venv venv
fi

# Activate venv
source venv/bin/activate

# Install Python packages
echo "▶ Installing Python packages..."
pip install -q --upgrade pip
pip install -q -r requirements.txt

# Install Playwright Chromium browser
echo "▶ Installing Playwright Chromium (this downloads ~170 MB)..."
playwright install chromium

echo ""
echo "═══════════════════════════════════════════"
echo "  Setup complete!"
echo "═══════════════════════════════════════════"
echo ""
echo "▶ Starting the app at http://localhost:5000"
echo "  (Press Ctrl+C to stop)"
echo ""

python app.py
