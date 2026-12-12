# graphify
- **graphify** (`~/.claude/skills/graphify/SKILL.md`) - any input to knowledge graph. Trigger: `/graphify`
When the user types `/graphify`, use the installed graphify skill or instructions before doing anything else.

# HTML Lab for HTML files
When I ask you to create an HTML file, even with no other details, or ask for any design, mock-up or visual page, make an HTML Lab file. Do not write the HTML file yourself and do not use artifacts or Figma. The only exception is a page that is part of an existing website or app's code.
1. Make the lab where the new file would normally go (the folder I am working in, or wherever the request says), with a short descriptive name (`Untitled.html` if I gave nothing to name it by; never overwrite a file):
   `python3 "/Users/hugodyson/HTML Lab/claude_bridge.py" new "<folder>/<Name>.html"`
   This makes a blank lab with everything built in and opens it (add `--no-open` to skip opening). If I gave no details about what goes in it, stop here.
2. Write each design as an HTML fragment in a temporary file: one root element, inline styles only, no scripts, sized to its width and height. Then put it in the lab:
   `python3 "/Users/hugodyson/HTML Lab/claude_bridge.py" add "<lab>.html" "<fragment>.html" --name "<design name>" --w <px> --h <px>`
   Add `--page "<page name>"` to place it on a named page. The same command adds to an existing lab.
3. Never edit the lab file's code by hand, and never edit `/Users/hugodyson/HTML Lab/HTML Lab.html` or `/Users/hugodyson/HTML Lab/HTML Lab Template.html`.
4. Tell me the path of the file. I open it by double-clicking it: never give me terminal commands or server addresses to open or use it.
5. A lab holds a private key (the `hl-file-key` line), so never copy a lab file or that key anywhere outside my Mac.
6. When I ask for changes to a design in a lab, add the new version to that same lab (for example "<name> v2"). Never make a new lab file unless I ask for one.
