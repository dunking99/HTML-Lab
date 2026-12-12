#!/bin/zsh
# Double-click, pick an HTML file, and a "- components.html" copy appears beside it.
f=$(osascript -e 'POSIX path of (choose file with prompt "Choose an HTML file")' 2>/dev/null) || exit 0
python3 "${0:A:h}/extract_components.py" "$f"
