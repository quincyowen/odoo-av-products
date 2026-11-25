# -*- coding: utf-8 -*-
"""Rule-based parser for quote dictation commands ("Add 2 LEA 1504D amps to the stage rack").

Pure Python (no Odoo import) so the same code runs inside Odoo and in the box-side
processor.  It only turns text into *intents*; matching product phrases to catalog
records is done by the caller with the product search index.

Intent shapes (all keys optional except 'op'):
  {'op': 'add',        'qty': 2, 'product': 'LEA 1504D amps', 'room': 'stage rack',
                       'supplier': 'ADI', 'accessory_of': 'SM58'}
  {'op': 'remove',     'product': 'SM58', 'room': 'stage'}
  {'op': 'set_qty',    'product': 'SM58', 'qty': 4, 'room': ...}
  {'op': 'move',       'product': 'SM58', 'room': 'lobby'}
  {'op': 'supplier',   'product': 'SM58', 'supplier': 'B&H'}
  {'op': 'option',     'product': 'Beta 87A', 'base': 'SM58'}
  {'op': 'discount',   'product': 'SM58', 'pct': 10} / {'amount': 25}
  {'op': 'price',      'product': 'SM58', 'price': 99}
  {'op': 'add_room',   'room': 'Stage Rack'}
  {'op': 'set_room',   'room': 'Stage Rack'}      (context for following segments)
  {'op': 'labor',      'hours': 0.1, 'description': 'setup', 'target': 'UPS'}   (manual labor line)
  {'op': 'factors',    'product': 'UPS', 'include': False}   (include / exclude a line from factors)
  {'op': 'factors',    'product': 'EcoFlow', 'include': False, 'factors': ['labor']}   (one chip)
  {'op': 'factor_pct', 'factor': 'labor', 'pct': 30}
v1.9 build by system:
  {'op': 'add', 'qty': 2, 'product': 'LEA 1504D amps', 'system': 'Audio'}      (no room yet = Unassigned)
  {'op': 'set_system', 'system': 'Audio'}                                      (context for following segments)
  {'op': 'move', 'product': 'amps', 'room': 'stage rack'} / {'system': 'Video'} / {'unassign': True}
"""
import re

NUMBER_WORDS = {
    'a': 1, 'an': 1, 'one': 1, 'single': 1, 'two': 2, 'pair': 2, 'a pair of': 2, 'couple': 2,
    'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8, 'nine': 9, 'ten': 10,
    'eleven': 11, 'twelve': 12, 'dozen': 12, 'thirteen': 13, 'fourteen': 14, 'fifteen': 15,
    'sixteen': 16, 'twenty': 20, 'twenty four': 24, 'thirty': 30, 'forty': 40, 'fifty': 50,
}
VERBS_ADD = r'(?:add|put|include|throw in|give me|we need|need|quote|spec|install|i want|plus)'
VERBS_REMOVE = r'(?:remove|delete|drop|take out|get rid of|kill|lose|no)'
_QTY = r'(?P<qty>\d+(?:\.\d+)?|a pair of|a couple of|couple of|pair of|' + '|'.join(
    sorted((re.escape(k) for k in NUMBER_WORDS), key=len, reverse=True)) + r')'
_ROOM_PREP = r'(?:to|in|into|inside|for|on|at)\s+(?:the\s+)?'
_SPLIT_RE = re.compile(
    r'\s*(?:;|\n|\.\s+|,?\s+then\s+|,?\s+and then\s+|,\s*(?=(?:also\s+)?(?:add|remove|delete|change|set|make|move|'
    r'switch|swap|use|buy|get|option|offer|new room|create room|discount|price|give|apply|take|sell|drop)\b)|\s+and\s+(?=(?:also\s+)?'
    r'(?:add|remove|delete|change|set|make|move|switch|swap|use|buy|option|offer|discount|price|put|give|apply|take|sell|drop)\b)'
    r'|\s+also\s+(?=(?:add|remove)))\s*', re.I)
FILLER_RE = re.compile(r'^(?:please|ok(?:ay)?|now|also|and|alright|hey grok(?: bot)?|grok(?: bot)?|so|then|let\'?s|lets|can you|could you)[\s,]+', re.I)


def to_number(text):
    if text is None:
        return None
    t = text.strip().lower()
    t = re.sub(r'\s+of$', '', t)
    if re.fullmatch(r'\d+(?:\.\d+)?', t):
        v = float(t)
        return int(v) if v.is_integer() else v
    t = t.replace('a couple', 'couple').replace('a pair', 'pair')
    return NUMBER_WORDS.get(t)


def clean_phrase(text):
    t = (text or '').strip(' .,:;!?"\'')
    t = re.sub(r'^(?:the|a|an|some|our|my|those|these|that|this)\s+', '', t, flags=re.I)
    t = re.sub(r'\s+(?:please|too|as well|also)$', '', t, flags=re.I)
    return t.strip(' .,:;!?"\'')


def clean_room(text):
    t = clean_phrase(text)
    t = re.sub(r'\s+(?:room|area|location)$', lambda m: m.group(0), t, flags=re.I)
    return t


SYSTEM_RE = re.compile(r'^(?:the\s+)?(?P<n>[a-z0-9&/\- ]{2,30}?)\s+(?:system|systems)$', re.I)
UNASSIGNED_RE = re.compile(r'^(?:the\s+)?(?:unassigned|no room|nowhere|general|tbd|to be determined)(?:\s+(?:room|area|list))?$', re.I)
_PLACE_SPLIT = re.compile(r'\s+(?:to|in|into|inside|for|on|at|under)\s+(?:the\s+)?', re.I)


def system_of(text):
    """'audio system' -> 'Audio' (None when the phrase does not say system)."""
    m = SYSTEM_RE.match(clean_phrase(text or ''))
    if not m:
        return None
    n = m.group('n').strip()
    return n if any(c.isupper() for c in n) else n.title()


def split_place(text):
    """'audio system to the stage rack' -> (room 'stage rack', system 'Audio')."""
    room = system = None
    for piece in _PLACE_SPLIT.split(text or ''):
        piece = clean_room(piece)
        if not piece:
            continue
        sysname = system_of(piece)
        if sysname and not system:
            system = sysname
        elif not room:
            room = piece
    return room, system


def split_segments(text):
    text = (text or '').strip()
    if not text:
        return []
    parts = [p for p in _SPLIT_RE.split(text) if p and p.strip()]
    out = []
    for p in parts:
        p = p.strip()
        while True:
            q = FILLER_RE.sub('', p)
            if q == p:
                break
            p = q
        if p:
            out.append(p.strip(' .'))
    return out


def _split_room(rest):
    """'LEA 1504D amps to the stage rack' -> ('LEA 1504D amps', 'stage rack')"""
    m = re.search(r'\s+' + _ROOM_PREP + r'(?P<room>[^,]+?)\s*(?:room|area)?$', rest, re.I)
    if m:
        room = clean_room(m.group('room'))
        product = rest[:m.start()]
        # "add a stand for the SM58" is an accessory, handled by caller
        return clean_phrase(product), room
    return clean_phrase(rest), None


def _split_supplier(rest):
    m = re.search(r'\s+(?:from|via|through|thru|buy(?:ing)? from|supplied by|sourced from)\s+(?P<sup>[^,]+?)$', rest, re.I)
    if m:
        return rest[:m.start()], clean_phrase(m.group('sup'))
    return rest, None


def _factor_key(word):
    w = (word or '').lower()
    if w.startswith(('extra', 'part', 'small')):
        return 'extras'
    if w.startswith(('ship', 'freight')):
        return 'shipping'
    return 'labor'


def parse_segment(seg, ctx_room=None):
    s = seg.strip()
    low = s.lower()

    # --- room creation / context ---------------------------------------
    m = re.match(r'^(?:add|create|new|make)\s+(?:a\s+)?(?:new\s+)?(?:room|area|location|zone)\s+(?:called\s+|named\s+)?(?P<room>.+)$', s, re.I) \
        or re.match(r'^(?:new|add|create)\s+(?P<room>.+?)\s+(?:room|area|location)$', s, re.I)
    if m:
        return [{'op': 'add_room', 'room': clean_room(m.group('room'))}]
    m = re.match(r'^(?:in|for|on|at|go to|switch to|now|over to|moving to)\s+(?:the\s+)?(?P<room>[^,:]+?)(?:\s*[,:]\s*|\s+)(?P<rest>(?:add|put|remove|delete|change|set|make|move|switch|swap|use|include|i want|we need|need)\b.*)$', s, re.I)
    if m:
        room = clean_room(m.group('room'))
        if system_of(room):
            return [{'op': 'set_system', 'system': system_of(room)}] + _with_system(parse_segment(m.group('rest'), None), system_of(room))
        return [{'op': 'set_room', 'room': room}] + parse_segment(m.group('rest'), room)
    m = re.match(r'^(?P<room>[^,:]{2,40}?)\s*:\s*(?P<rest>.+)$', s)
    if m and not re.search(r'\d', m.group('room')):
        room = clean_room(m.group('room'))
        if system_of(room):
            return [{'op': 'set_system', 'system': system_of(room)}] + _with_system(parse_segment(m.group('rest'), None), system_of(room))
        return [{'op': 'set_room', 'room': room}] + parse_segment(m.group('rest'), room)
    m = re.match(r'^(?:in|for|go to|switch to|over to)\s+(?:the\s+)?(?P<room>[^,]+)$', s, re.I)
    if m:
        room = clean_room(m.group('room'))
        if system_of(room):
            return [{'op': 'set_system', 'system': system_of(room)}]
        return [{'op': 'set_room', 'room': room}]

    # --- factor percentages ("set labor factor to 30%", "extras 12 percent") ----
    m = re.match(r'^(?:set|change|make|use|bump|drop|put)?\s*(?:the\s+)?(?P<f>extras?|parts|smalls|labou?r|install(?:ation)?|shipping|freight)'
                 r'\s+(?:factor|percentage|percent|pct|rate)?\s*(?:to|at|=|of)?\s*(?P<v>\d+(?:\.\d+)?)\s*(?:%|percent|pct)$', s, re.I)
    if m:
        f = m.group('f').lower()
        f = 'extras' if f.startswith(('extra', 'part', 'small')) else 'shipping' if f in ('shipping', 'freight') else 'labor'
        return [{'op': 'factor_pct', 'factor': f, 'pct': float(m.group('v'))}]

    # --- per-factor chips ("no labor on the EcoFlow", "charge shipping on the UPS") ---------
    _F = r'(?P<f>labou?r|install(?:ation)?|extras?|parts(?:\s*(?:and|&)\s*smalls)?|smalls|shipping|freight)'
    m = re.match(r'^(?:no|don\'?t\s+(?:charge|add|apply|factor)|do not\s+(?:charge|add|apply|factor)|skip|remove|drop|take\s+off|turn\s+off|kill)\s+(?:the\s+)?'
                 + _F + r'(?:\s+(?:factor|charge|percentage))?\s+(?:on|for|from|to)\s+(?:the\s+|all\s+(?:the\s+)?)?(?P<p>.+)$', s, re.I) \
        or re.match(r'^(?:exclude|leave|take|keep|pull)\s+(?:the\s+)?(?P<p>.+?)\s+(?:out\s+of|from|off)\s+(?:the\s+)?' + _F + r'(?:\s+factor)?$', s, re.I)
    if m:
        return [{'op': 'factors', 'product': clean_phrase(m.group('p')), 'include': False, 'factors': [_factor_key(m.group('f'))]}]
    m = re.match(r'^(?:charge|apply|turn\s+on|include|(?:add|put)\s+(?:the\s+)?(?:\w+\s+)?back)\s+(?:the\s+)?' + _F
                 + r'(?:\s+(?:factor|charge))?(?:\s+back)?\s+(?:on|for|to)\s+(?:the\s+)?(?P<p>.+)$', s, re.I) \
        or re.match(r'^(?:add|put)\s+' + _F + r'(?:\s+(?:factor|charge))?\s+back\s+(?:on|for|to)\s+(?:the\s+)?(?P<p>.+)$', s, re.I)
    if m:
        return [{'op': 'factors', 'product': clean_phrase(m.group('p')), 'include': True, 'factors': [_factor_key(m.group('f'))]}]

    # --- include / exclude from factors ----------------------------------------
    m = re.match(r'^(?:exclude|leave|take|keep|pull)\s+(?:the\s+)?(?P<p>.+?)\s+(?:out\s+of|from|off|outside)\s+(?:the\s+)?factors?(?:\s+pricing)?$', s, re.I) \
        or re.match(r'^(?:don\'?t|do not|no)\s+factor\s+(?:the\s+)?(?P<p>.+)$', s, re.I)
    if m:
        return [{'op': 'factors', 'product': clean_phrase(m.group('p')), 'include': False}]
    m = re.match(r'^(?:include|put|add)\s+(?:the\s+)?(?P<p>.+?)\s+(?:back\s+)?(?:in|into|to)\s+(?:the\s+)?factors?(?:\s+pricing)?$', s, re.I) \
        or re.match(r'^factor\s+(?:the\s+)?(?P<p>.+?)(?:\s+again)?$', s, re.I)
    if m:
        return [{'op': 'factors', 'product': clean_phrase(m.group('p')), 'include': True}]

    # --- quick manual labor ("add 0.1 hr setup for the UPS", "2 hours programming in the rack") ---
    m = re.match(r'^(?:add|put|plus|quote|give|include)?\s*(?:an?\s+)?(?P<h>\d*\.?\d+|half an?|a half|an?|one|two|three|four|five|six|eight|ten)\s*'
                 r'(?:hrs?|hours?)\b\s*(?:of\s+)?(?P<d>.*?)\s*'
                 r'(?:(?:for|on|to|in|into|at)\s+(?:the\s+)?(?P<t>[^,]+))?$', s, re.I)
    if m:
        h = m.group('h').lower()
        hours = 0.5 if 'half' in h else 1.0 if h in ('a', 'an') else to_number(h)
        desc = re.sub(r'\b(?:labou?r|time|line)\b', ' ', m.group('d') or '', flags=re.I)
        desc = ' '.join(desc.split())
        it = {'op': 'labor', 'hours': float(hours or 0.1),
              'description': desc[:1].upper() + desc[1:] if desc else 'Labor'}
        if m.group('t'):
            it['target'] = clean_phrase(m.group('t'))
        elif ctx_room:
            it['room'] = ctx_room
        return [it]

    # --- options / alternates --------------------------------------------
    m = re.match(r'^(?:add|offer|give|include|quote)?\s*(?:an?\s+)?(?:option(?:al)?|alternate|alternative|upgrade)\s*(?:of|for|:)?\s*(?P<a>.+?)\s+(?:as an?\s+(?:option|alternate|alternative|upgrade)\s+)?(?:for|to|instead of|in place of|over|against|vs\.?|versus)\s+(?:the\s+)?(?P<b>.+)$', s, re.I) \
        or re.match(r'^(?:add|offer|include|quote)\s+(?P<a>.+?)\s+as\s+(?:an?\s+)?(?:option|alternate|alternative|upgrade)\s+(?:for|to|on|instead of)\s+(?:the\s+)?(?P<b>.+)$', s, re.I) \
        or re.match(r'^(?:offer|option)\s+(?:the\s+)?(?P<a>.+?)\s+instead of\s+(?:the\s+)?(?P<b>.+)$', s, re.I)
    if m:
        return [{'op': 'option', 'product': clean_phrase(m.group('a')), 'base': clean_phrase(m.group('b'))}]

    # --- supplier ----------------------------------------------------------
    m = re.match(r'^(?:switch|change|set|swap|use)\s+(?:the\s+)?(?:supplier|vendor|distributor)\s+(?:for|on|of)\s+(?:the\s+)?(?P<p>.+?)\s+to\s+(?P<s>.+)$', s, re.I) \
        or re.match(r'^(?:buy|get|order|source)\s+(?:the\s+)?(?P<p>.+?)\s+(?:from|through|via|thru)\s+(?P<s>.+)$', s, re.I) \
        or re.match(r'^(?:use|switch to|swap to)\s+(?P<s>.+?)\s+(?:for|on)\s+(?:the\s+)?(?P<p>.+)$', s, re.I)
    if m:
        return [{'op': 'supplier', 'product': clean_phrase(m.group('p')), 'supplier': clean_phrase(m.group('s'))}]

    # --- discount / price ----------------------------------------------------
    m = re.match(r'^(?:give|apply|add|set|take|put)?\s*(?:an?\s+)?(?P<v>\d+(?:\.\d+)?)\s*(?P<u>%|percent|dollars?|\$)?\s*(?:off|discount)\s+(?:on|of|for|to)?\s*(?:the\s+)?(?P<p>.+)$', s, re.I) \
        or re.match(r'^(?:discount)\s+(?:the\s+)?(?P<p>.+?)\s+(?:by\s+)?\$?(?P<v>\d+(?:\.\d+)?)\s*(?P<u>%|percent|dollars?)?$', s, re.I)
    if m:
        unit = (m.group('u') or '%').lower()
        v = float(m.group('v'))
        if '$' in s[:m.start('v') + 1] or unit.startswith('dollar') or unit == '$':
            return [{'op': 'discount', 'product': clean_phrase(m.group('p')), 'amount': v}]
        return [{'op': 'discount', 'product': clean_phrase(m.group('p')), 'pct': v}]
    m = re.match(r'^(?:set|make|change)\s+(?:the\s+)?(?:price|sell price|sell)\s+(?:of|for|on)\s+(?:the\s+)?(?P<p>.+?)\s+(?:to|at)\s+\$?(?P<v>\d+(?:[.,]\d+)?)$', s, re.I) \
        or re.match(r'^(?:sell|price)\s+(?:the\s+)?(?P<p>.+?)\s+(?:at|for)\s+\$?(?P<v>\d+(?:[.,]\d+)?)$', s, re.I)
    if m:
        return [{'op': 'price', 'product': clean_phrase(m.group('p')), 'price': float(m.group('v').replace(',', ''))}]

    # --- move ------------------------------------------------------------------
    m = re.match(r'^(?:move|put|relocate|shift)\s+(?:the\s+)?(?P<p>.+?)\s+(?:to|into|in)\s+(?:the\s+)?(?P<r>.+)$', s, re.I)
    if m and not re.match(r'^' + _QTY + r'\s', m.group('p'), re.I) and low.startswith(('move', 'relocate', 'shift')):
        target = clean_room(m.group('r'))
        it = {'op': 'move', 'product': clean_phrase(m.group('p'))}
        if UNASSIGNED_RE.match(target):
            it['unassign'] = True
        else:
            room, system = split_place(target)
            if room:
                it['room'] = room
            if system:
                it['system'] = system
        return [it]

    # --- quantity changes ----------------------------------------------------
    m = re.match(r'^(?:change|set|make|update|bump|increase|decrease|drop|reduce)\s+(?:the\s+)?(?:qty|quantity|count|number)\s+(?:of|for|on)\s+(?:the\s+)?(?P<p>.+?)\s+(?:to)\s+' + _QTY + r'$', s, re.I) \
        or re.match(r'^(?:change|set|make|update|bump|increase|decrease|drop|reduce)\s+(?:the\s+)?(?P<p>.+?)\s+(?:qty|quantity|count)?\s*(?:to)\s+' + _QTY + r'$', s, re.I) \
        or re.match(r'^(?:make\s+(?:it|that|those|them)|actually|change\s+(?:it|that)\s+to|make that)\s+' + _QTY + r'\s+(?P<p>.+)$', s, re.I) \
        or re.match(r'^(?:we need|need)\s+' + _QTY + r'\s+(?P<p>.+?)\s+(?:not|instead of)\s+\S+$', s, re.I)
    if m:
        p, room = _split_room(m.group('p'))
        return [{'op': 'set_qty', 'product': p, 'qty': to_number(m.group('qty')), 'room': room or ctx_room}]
    m = re.match(r'^(?:one|1)\s+more\s+(?P<p>.+)$', s, re.I) or re.match(r'^another\s+(?P<p>.+)$', s, re.I)
    if m:
        p, room = _split_room(m.group('p'))
        return [{'op': 'add', 'qty': 1, 'product': p, 'room': room or ctx_room, 'increment': True}]

    # --- remove ------------------------------------------------------------------
    m = re.match(r'^' + VERBS_REMOVE + r'\s+(?:the\s+|all\s+(?:the\s+)?)?(?P<rest>.+)$', s, re.I)
    if m:
        rest = m.group('rest')
        qty = None
        mq = re.match(r'^' + _QTY + r'\s+(?P<p>.+)$', rest, re.I)
        if mq and to_number(mq.group('qty')):
            qty, rest = to_number(mq.group('qty')), mq.group('p')
        mr = re.search(r'\s+(?:from|in|out of|off)\s+(?:the\s+)?(?P<room>.+)$', rest, re.I)
        room = None
        if mr:
            room, rest = clean_room(mr.group('room')), rest[:mr.start()]
        intent = {'op': 'remove', 'product': clean_phrase(rest), 'room': room or ctx_room}
        if qty:
            intent['qty'] = qty
        return [intent]

    # --- add -------------------------------------------------------------------------
    m = re.match(r'^' + VERBS_ADD + r'\s+(?P<rest>.+)$', s, re.I)
    rest = m.group('rest') if m else None
    if rest is None:
        mq = re.match(r'^' + _QTY + r'\s+(?P<rest>.+)$', s, re.I)
        if mq and to_number(mq.group('qty')) and re.match(r'\d', mq.group('qty')):
            rest = s
    if rest is not None:
        _q = _QTY.replace('?P<qty>', '?:')
        parts = re.split(r'(?:\s+and\s+|,\s*)(?=' + _q + r'\s)', rest, flags=re.I)
        parts = [x for x in parts if x and x.strip() and to_number(x) is None]
        if len(parts) > 1:
            out, room = [], ctx_room
            for part in parts:
                got = parse_segment('add ' + part.strip(), room)
                for it in got:
                    if it.get('room') and not it.get('maybe_accessory_of'):
                        room = it['room']
                out.extend(got)
            last_room = next((it['room'] for it in reversed(out) if it.get('room') and not it.get('maybe_accessory_of')), None)
            for it in out:
                if not it.get('room') and last_room:
                    it['room'] = last_room
            return out
        qty = 1
        mq = re.match(r'^' + _QTY + r'\s+(?P<p>.+)$', rest, re.I)
        if mq and to_number(mq.group('qty')) is not None and not re.match(UNIT_WORDS, mq.group('p'), re.I):
            qty, rest = to_number(mq.group('qty')), mq.group('p')
            rest = re.sub(r'^(?:x|qty|of)\s+', '', rest, flags=re.I)
        mx = re.search(r'\s+(?:x|qty|quantity)\s*(?P<n>\d+)\b', rest, re.I)
        if mx:
            qty, rest = int(mx.group('n')), rest[:mx.start()] + rest[mx.end():]
        rest, supplier = _split_supplier(rest)
        accessory_of = None
        ma = re.search(r'\s+(?:for|with|to go with|on)\s+(?:the|each|every|that)\s+(?P<b>[A-Za-z0-9][^,]*?)\s*$', rest, re.I)
        product, room = _split_room(rest)
        system = None
        if room:
            room, system = split_place(room)
            if system and not room:
                # "amps for the audio system in the stage rack" / "... to the audio system"
                p2, r2 = _split_room(product)
                if r2:
                    product, room = p2, split_place(r2)[0]
        if ma and room and not system:
            # "a stand for the SM58" vs "amps for the stage rack": caller decides by
            # checking whether the target is a line on the quote or a room.
            accessory_of = room
        intent = {'op': 'add', 'qty': qty, 'product': product, 'room': room or (None if system else ctx_room)}
        if system:
            intent['system'] = system
        if room is None and ctx_room and not system:
            intent['room_from_context'] = True
        if accessory_of:
            intent['maybe_accessory_of'] = accessory_of
        if supplier:
            intent['supplier'] = supplier
        return [intent]
    return [{'op': 'unknown', 'text': s}]


def _with_system(intents, system):
    for it in intents:
        if it['op'] in ('add', 'labor') and not it.get('system') and not it.get('target') \
                and not it.get('maybe_accessory_of'):
            it['system'] = system
    return intents


def parse(text, current_room=None, current_system=None):
    """Return {'intents': [...], 'unparsed': [...], 'segments': [...]}.
    current_system (v1.9 By System view): items with no room named go to that system, room Unassigned."""
    intents, unparsed = [], []
    room = None if current_system and not current_room else current_room
    system = current_system
    segments = split_segments(text)
    for seg in segments:
        got = parse_segment(seg, room)
        if system:
            _with_system(got, system)
        for it in got:
            it.setdefault('source', seg)
            if it['op'] == 'unknown':
                unparsed.append(seg)
            elif it['op'] == 'set_system':
                system, room = it['system'], None
            elif it['op'] in ('set_room', 'add_room'):
                room, system = it['room'], None
            elif it['op'] == 'labor' and not it.get('target') and room and not it.get('room'):
                it['room'] = room
            elif it.get('room') and it['op'] in ('add',) and not it.get('maybe_accessory_of'):
                room = it['room']
            intents.append(it)
    return {'intents': intents, 'unparsed': unparsed, 'segments': segments}


# ---------------------------------------------------------------------------
# Search helpers shared by the Odoo index and the box-side fuzzy matcher
# ---------------------------------------------------------------------------
SYNONYM_GROUPS = [
    ['mic', 'mics', 'microphone', 'microphones', 'mike'],
    ['amp', 'amps', 'amplifier', 'amplifiers', 'poweramp'],
    ['speaker', 'speakers', 'loudspeaker', 'loudspeakers', 'spkr', 'cabinet', 'box'],
    ['sub', 'subs', 'subwoofer', 'subwoofers'],
    ['display', 'displays', 'tv', 'tvs', 'television', 'monitor', 'screen', 'flat panel', 'flatpanel', 'lcd', 'led display'],
    ['projector', 'projectors', 'pj'],
    ['cable', 'cables', 'cord', 'cords', 'lead', 'leads', 'wire'],
    ['switch', 'switches', 'network switch', 'ethernet switch'],
    ['stand', 'stands', 'tripod'],
    ['ap', 'access point', 'wap', 'wifi', 'wi-fi', 'wireless access point'],
    ['dsp', 'processor', 'processing'],
    ['mixer', 'mixers', 'console', 'desk', 'mixing console', 'board'],
    ['camera', 'cameras', 'cam', 'ptz'],
    ['handheld', 'hand held', 'hand-held'],
    ['wired', 'corded', 'cabled'],
    ['vocal', 'vocals', 'voice', 'singing', 'singer'],
    ['instrument', 'instruments', 'inst'],
    ['di', 'direct box', 'di box'],
    ['rack', 'racks', 'rackmount', 'rack mount'],
    ['mount', 'mounts', 'bracket', 'brackets'],
    ['light', 'lights', 'lighting', 'fixture', 'fixtures', 'luminaire'],
    ['ups', 'battery backup'],
    ['pdu', 'power distribution', 'power strip'],
]
SYNONYMS = {}
for _g in SYNONYM_GROUPS:
    for _w in _g:
        SYNONYMS.setdefault(_w, set()).update(x for x in _g if ' ' not in x or x == _w)
UNIT_WORDS = r'(?:in|inch|inches|"|”|ft|feet|foot|\'|w|watt|watts|ch|channel|channels|port|ports|u|ru|mm|cm|m|k|hz|ohm|ohms|v|volt|gb|tb|zone|zones|way)\b'
STOP_TOKENS = {'the', 'a', 'an', 'of', 'for', 'and', 'with', 'to', 'in', 'on', 'some', 'x', 'pcs', 'pc', 'ea', 'each',
               'unit', 'units', 'piece', 'pieces'}


def tokens(text):
    return [t for t in re.findall(r'[a-z0-9]+(?:[-/.][a-z0-9]+)*', (text or '').lower()) if t not in STOP_TOKENS]


def token_variants(tok):
    tok = tok.lower()
    out = {tok}
    compact = re.sub(r'[^a-z0-9]', '', tok)
    if compact:
        out.add(compact)
    out |= SYNONYMS.get(tok, set())
    if len(tok) > 3 and tok.endswith('s') and not tok.endswith('ss') and not re.search(r'\d', tok):
        out.add(tok[:-1])
        out |= SYNONYMS.get(tok[:-1], set())
    return {v for v in out if v}


def mpn_compact(text):
    return re.sub(r'[^a-z0-9]', '', (text or '').lower())


def guess_new_product(phrase, known_brands=()):
    """Split an unknown product phrase into brand / model / kind for the inline create form."""
    words = (phrase or '').split()
    brand = model = ''
    known = {b.lower(): b for b in known_brands if b}
    rest = list(words)
    for n in (3, 2, 1):
        cand = ' '.join(words[:n]).lower()
        if cand in known:
            brand, rest = known[cand], words[n:]
            break
    model_words = [w for w in rest if re.search(r'\d', w)]
    if model_words:
        idx = rest.index(model_words[0])
        start = idx
        # "Crown XLS 2502": upper-case series words right before the number belong to the model
        while start > (0 if brand else 1) and re.fullmatch(r'[A-Z][A-Z\-]{0,5}', rest[start - 1]):
            start -= 1
        model = ' '.join(rest[start:idx + 1]).upper()
        if not brand and start > 0:
            brand = ' '.join(rest[:start])
        kind_words = rest[idx + 1:] if idx + 1 < len(rest) else []
    else:
        kind_words = rest
    kind = ' '.join(kind_words)
    k = kind.lower().rstrip('s')
    canonical = {'amp': 'Amplifier', 'mic': 'Microphone', 'sub': 'Subwoofer', 'speaker': 'Speaker', 'tv': 'Display',
                 'display': 'Display', 'switch': 'Network Switch', 'cable': 'Cable', 'stand': 'Stand',
                 'projector': 'Projector', 'camera': 'Camera'}
    kind = canonical.get(k, kind.title() if kind else '')
    name = ' '.join(x for x in [brand, model, kind] if x) or phrase
    return {'brand': brand.strip(), 'model': model, 'kind': kind, 'name': name.strip()}
