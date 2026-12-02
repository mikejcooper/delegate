"""The objects a step acted on or with (an email, a case, a post, a person…), with ids where code can find them.

Steps carry them in an `objects` field:  type: label [id]; type: label [id]; …
The model names items from what was on screen; this module adds the ids that URLs and window titles give for
free, so the same object gets the same id across steps, apps and days (that is what links steps into paths).

    from_capture(url, title, app)   -> [(type, label, id)]
    merge(text, found)              -> the objects text with the found ids added (no duplicates)
"""
import re
from urllib.parse import parse_qs, unquote, urlparse

TYPES = ("email", "case", "ticket", "invoice", "order", "doc", "post", "article", "person", "org", "chat", "url")

# (host contains, path regex, type, label template) · the id is the matched URL part
URL_RULES = [
    ("linkedin.com", r"^/in/([^/]+)", "person", "LinkedIn {0}"),
    ("linkedin.com", r"^/company/([^/]+)", "org", "LinkedIn {0}"),
    ("linkedin.com", r"^/feed/update/(urn:li:[^/]+)", "post", "LinkedIn post"),
    ("linkedin.com", r"^/messaging/thread/([^/]+)", "chat", "LinkedIn messages"),
    ("x.com", r"^/([^/]+)/status/(\d+)", "post", "post by @{0}"),
    ("twitter.com", r"^/([^/]+)/status/(\d+)", "post", "post by @{0}"),
    ("mail.google.com", r"#[^/]+/([A-Za-z0-9]{12,})$", "email", "Gmail message"),
    ("outlook.", r"/(?:id|mail/[^/]+/id)/([^/?]+)", "email", "Outlook message"),
    ("docs.google.com", r"^/(?:document|spreadsheets|presentation)/d/([^/]+)", "doc", "Google doc"),
    ("notion.so", r"([0-9a-f]{32})", "doc", "Notion page"),
    (".atlassian.net", r"/browse/([A-Z][A-Z0-9]+-\d+)", "ticket", "{0}"),
    ("github.com", r"^/([^/]+/[^/]+)/(?:issues|pull)/(\d+)", "ticket", "{0}#{1}"),
    ("lightning.force.com", r"/r/Case/([A-Za-z0-9]{15,18})", "case", "Salesforce case"),
    ("lightning.force.com", r"/r/(Account|Contact|Opportunity|Lead)/([A-Za-z0-9]{15,18})", "org", "Salesforce {0}"),
    ("xero.com", r"(?:InvoiceID|invoiceId)=([0-9a-f-]{36})", "invoice", "Xero invoice"),
    ("youtube.com", r"^/watch", "post", "YouTube video"),
    ("slack.com", r"/(?:client|archives)/[A-Z0-9]+/([CDG][A-Z0-9]+)", "chat", "Slack channel"),
]
# ids written in window titles and page text
TEXT_RULES = [                                                       # first match for a given id wins
    (r"\b((?:INV|inv)-?\d{3,10})\b", "invoice"),
    (r"\b(?:invoice|Invoice)\s*(?:no\.?|number|#)?\s*([A-Z0-9-]{3,15}\d)\b", "invoice"),
    (r"\b(?:case|Case|CASE)\s*#?\s*(\d{5,10})\b", "case"),
    (r"\b(?:order|Order)\s*#\s*([A-Z0-9-]{4,15})\b", "order"),
    (r"\b((?!INV-)[A-Z][A-Z0-9]{1,9}-\d{1,6})\b", "ticket"),         # ABC-123
]
DOC_APPS = {"Microsoft Excel", "Microsoft Word", "Microsoft PowerPoint", "Numbers", "Pages", "Keynote", "Preview", "TextEdit"}


def from_capture(url, title, app):
    """Items with ids from a capture's URL and window title."""
    out = []
    if url:
        u = urlparse(url)
        host, path = u.netloc.lower(), u.path + (f"#{u.fragment}" if u.fragment else "")
        for h, rx, typ, label in URL_RULES:
            if h in host:
                m = re.search(rx, path if "?" not in rx and "=" not in rx else url)
                if m:
                    g = [unquote(x) for x in m.groups()]
                    ident = f"{host.removeprefix('www.')}{u.path.rstrip('/')}" if typ != "post" or "youtube" not in host else \
                        f"youtube.com/watch?v={parse_qs(u.query).get('v', [''])[0]}"
                    if typ in ("ticket", "case", "invoice", "email", "doc", "chat") and g:
                        ident = g[-1]
                    if ident.endswith(("=", "/watch")):      # no id in the stored URL (query strings are not kept)
                        break
                    out.append((typ, label.format(*g), ident))
                    break
    if title:
        got = set()
        for rx, typ in TEXT_RULES:
            for m in re.finditer(rx, title):
                if m.group(1) not in got:
                    got.add(m.group(1))
                    out.append((typ, m.group(1), m.group(1)))
        if app in DOC_APPS:
            name = re.sub(r"\s*[-—]\s*(Saved|Edited).*$", "", title).strip()
            if name:
                out.append(("doc", name, name))
    return out


def merge(items_text, found):
    """Add found (type, label, id) to the model's items text unless that id (or label) is already there."""
    text = (items_text or "").strip().strip("-").strip()
    have = text.lower()
    add = []
    for typ, label, ident in found:
        if ident and ident.lower() in have or label.lower() in have:
            continue
        add.append(f"{typ}: {label} [{ident}]")
        have += " " + ident.lower()
    return "; ".join(x for x in [text] + add if x)
