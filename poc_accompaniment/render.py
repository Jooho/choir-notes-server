import verovio, json, sys
from music21 import corpus
PIECES = {
  'beach': 'beach/prayer_of_a_tired_child.musicxml',
  'aloha': 'liliuokalani/aloha_oe.mxl',
  'lindenbaum': 'schubert/Lindenbaum.xml',
  'lascia': 'handel/rinaldo/Lascia_chio_pianga.mxl',
}
tk = verovio.toolkit()
tk.setOptions({'pageWidth': 2100, 'pageHeight': 2970, 'scale': 45, 'adjustPageHeight': False,
               'footer': 'none', 'header': 'none', 'pageMarginLeft': 80, 'pageMarginRight': 80, 'pageMarginTop': 80, 'pageMarginBottom': 80})
info = {}
for name, path in PIECES.items():
    p = str(corpus.getWork(path))
    if p.endswith('.mxl'):
        import zipfile, re
        z = zipfile.ZipFile(p); inner = [n for n in z.namelist() if n.endswith(('.xml','.musicxml')) and not n.startswith('META')][0]
        data = z.read(inner).decode('utf-8')
    else:
        data = open(p, encoding='utf-8').read()
    tk.loadData(data)
    n = tk.getPageCount(); info[name] = {'source': p, 'pages': n}
    for i in range(1, n + 1):
        open(f'pages/{name}-{i}.svg', 'w').write(tk.renderToSVG(i))
json.dump(info, open('pages/info.json', 'w'), indent=1)
print(info)
