"""Compile reviewed bilingual tutorial HTML into an offline subsection index."""
from html.parser import HTMLParser
from pathlib import Path
import hashlib
import json
import sys
from collections import Counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from panel.knowledge import terms
from panel.version import VERSION


class ManualParser(HTMLParser):
    def __init__(self, language):
        super().__init__()
        self.language, self.topic, self.title = language, '', ''
        self.capture, self.text, self.current = None, [], None
        self.entries = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'section':
            self.topic = attrs.get('data-guide-section', '')
        if tag in ('h2', 'h3', 'p', 'li', 'th', 'td', 'figcaption'):
            self.capture, self.text = tag, []
        if tag == 'img' and self.current:
            self.current['images'].append({'src': attrs['src'], 'alt': attrs.get('alt', '')})

    def handle_data(self, data):
        if self.capture:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag != self.capture:
            return
        text = ''.join(self.text).strip()
        if tag == 'h2':
            self.title = text
            self.new_entry(text)
        elif tag == 'h3':
            self.new_entry(text)
        elif tag == 'li' and self.language == 'en':
            self.new_entry(text.split('. ')[0][:110])
            self.current['text'] = text
        elif tag == 'figcaption':
            pass
        elif self.current and text:
            self.current['text'] += ('\n• ' if tag == 'li' else '\n')+text
        self.capture = None

    def new_entry(self, title):
        self.current = dict(id=f'{self.language}-{self.topic}-{len(self.entries)}', language=self.language,
                            topic=self.topic, title=title, section=self.title, text='', images=[])
        self.entries.append(self.current)


entries, hashes = [], {}
for language, suffix in [('zh',''),('en','.en')]:
    path = ROOT/f'web/guide/content{suffix}.html'
    parser = ManualParser(language)
    parser.feed(path.read_text(encoding='utf-8'))
    for entry in parser.entries:
        if not entry['text'].strip():
            continue
        entry['terms'] = dict(Counter(terms(entry['title']*3+' '+entry['text'])))
        entries.append(entry)
    hashes[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
for filename, prefix in [('assistant-faq.json','faq'),('robot-basics.json','robot')]:
    faq_path = ROOT/'web/guide'/filename
    for faq in json.loads(faq_path.read_text(encoding='utf-8')):
        for language in ('zh','en'):
            title = faq['title_en'] if language == 'en' else faq['title']
            text = faq['text_en'] if language == 'en' else faq['text']
            entries.append(dict(id=language+'-'+prefix+'-'+faq['id'], language=language, topic=faq['topic'],
                                title=title, section=title, text=text, curated=True,
                                category='robot' if prefix=='robot' else 'operation',
                                evidence=faq.get('evidence',[]), level=faq.get('level',''),
                                reviewed=faq.get('reviewed',''),scope=faq.get('scope',''),
                                document=('/guide/robot-basics'+('.en' if language=='en' else '')+'.html#'+faq['id']) if prefix=='robot' else '',
                                images=[{'src':'/guide/images/'+faq['image'],'alt':title}] if faq.get('image') else [],
                                terms=dict(Counter(terms(title*2+' '+faq['queries']+' '+text)))))
    hashes[faq_path.name] = hashlib.sha256(faq_path.read_bytes()).hexdigest()
out = ROOT/'web/guide/knowledge.json' 
out.write_text(json.dumps(dict(version=VERSION, sources=hashes, entries=entries), ensure_ascii=False, separators=(',',':')), encoding='utf-8')
print(f'Knowledge {VERSION}: {len(entries)} indexed subsections, {out.stat().st_size} bytes')
