#!/usr/bin/env python3
"""Count the designs in an HTML file by reading its code only (nothing is run).
Usage: python3 count_designs.py file.html [more.html ...]"""
import re, sys, collections
from html.parser import HTMLParser

STR = r'''("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)'''
# an object that starts {id|n|num:..., name|title|label:...}  (keys may be quoted)
ENTRY = re.compile(r'\{\s*["\']?(?:id|n|num|number)["\']?\s*:\s*' + STR +
                   r'\s*,\s*["\']?(?:name|title|label)["\']?\s*:\s*' + STR)

def from_lists(code):
    """Designs declared as data: ids like W1, W2... / T1, T2... (prefix + number)."""
    groups = collections.defaultdict(dict)
    last, run = {}, collections.Counter()
    for m in ENTRY.finditer(code):
        ident, name = m.group(1)[1:-1], m.group(2)[1:-1]
        p = re.fullmatch(r'(.*?)[-_ ]?(\d+)', ident)
        if not p: continue
        prefix, number = p.group(1), int(p.group(2))
        if number <= last.get(prefix, 0): run[prefix] += 1
        last[prefix] = number
        key = prefix if not run[prefix] else f'{prefix or "list"} #{run[prefix] + 1}'
        groups[key][ident] = name
    return {k: v for k, v in groups.items() if len(v) >= 2}

VOID = set('area base br col embed hr img input link meta source track wbr'.split())

class Tree(HTMLParser):
    def __init__(self):
        super().__init__()
        self.root = {'sig': None, 'kids': []}
        self.stack = [('', self.root)]
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        node = {'sig': (tag, ' '.join(sorted((a.get('class') or '').split()))),
                'name': a.get('data-name') or a.get('aria-label') or a.get('id'), 'kids': []}
        self.stack[-1][1]['kids'].append(node)
        if tag not in VOID: self.stack.append((tag, node))
    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                return

def from_markup(html):
    """Fallback for hand-written pages: the outermost repeated, classed boxes."""
    t = Tree(); t.feed(html)
    found, queue = [], [t.root]
    while queue:
        node = queue.pop(0)
        same = collections.defaultdict(list)
        for k in node['kids']:
            if k['sig'][0] in ('div', 'section', 'article', 'figure') and k['sig'][1] and k['kids']:
                same[k['sig']].append(k)
        taken = [k for v in same.values() if len(v) >= 2 for k in v]
        found += taken
        queue += [k for k in node['kids'] if k not in taken]
    return found

for path in sys.argv[1:]:
    src = open(path, encoding='utf-8', errors='replace').read()
    print(path.rsplit('/', 1)[-1])
    lists = from_lists(src)
    if lists:
        print(f'  {sum(map(len, lists.values()))} designs (from data lists in the code)')
        for prefix, items in lists.items():
            print(f'    {prefix or "(numbers)"}: {len(items)} - ' + ', '.join(items.values()))
        continue
    markup = re.sub(r'<(script|style)\b.*?</\1\s*>', '', src, flags=re.S | re.I)
    boxes = from_markup(markup)
    if boxes:
        print(f'  {len(boxes)} repeated boxes (a guess from the HTML structure)')
        for kind, n in collections.Counter(b['sig'] for b in boxes).most_common():
            print(f'    {n} x <{kind[0]} class="{kind[1][:60]}">')
    else:
        print('  Cannot tell from the code alone.')
