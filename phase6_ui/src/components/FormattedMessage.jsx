import { Fragment } from 'react';

/**
 * Renders the small markdown subset the assistant uses (headings, **bold**, bullet and numbered lists,
 * horizontal rules, links) as React elements. No HTML is injected, so model output cannot add markup.
 */
const INLINE = /(\*\*[^*]+\*\*|\[[^\]]+\]\(https?:\/\/[^)\s]+\)|https?:\/\/[^\s)]+)/g;

function inline(text, keyBase) {
  return text.split(INLINE).map((part, i) => {
    if (!part) return null;
    const key = `${keyBase}-${i}`;
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      return <strong key={key} className="font-semibold">{part.slice(2, -2)}</strong>;
    }
    const md = part.match(/^\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)$/);
    if (md) return <Link key={key} href={md[2]}>{md[1]}</Link>;
    if (/^https?:\/\//.test(part)) {
      const url = part.replace(/[.,;:]+$/, '');
      const tail = part.slice(url.length);
      return (
        <Fragment key={key}>
          <Link href={url}>{url}</Link>
          {tail}
        </Fragment>
      );
    }
    return <Fragment key={key}>{part}</Fragment>;
  });
}

function Link({ href, children }) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className="text-primary underline underline-offset-2 break-all">
      {children}
    </a>
  );
}

export default function FormattedMessage({ text }) {
  const lines = String(text || '').replace(/\r\n/g, '\n').split('\n');
  const blocks = [];
  let list = null;

  const flush = () => {
    if (list) {
      blocks.push(list);
      list = null;
    }
  };

  lines.forEach((raw, i) => {
    const line = raw.trimEnd();
    const bullet = line.match(/^\s*[*-]\s+(.*)$/);
    const numbered = line.match(/^\s*(\d+)[.)]\s+(.*)$/);
    const heading = line.match(/^\s*#{1,6}\s+(.*)$/);

    if (bullet) {
      if (!list || list.type !== 'ul') {
        flush();
        list = { type: 'ul', items: [] };
      }
      list.items.push({ i, text: bullet[1] });
    } else if (numbered) {
      if (!list || list.type !== 'ol') {
        flush();
        list = { type: 'ol', items: [] };
      }
      list.items.push({ i, text: numbered[2] });
    } else if (heading) {
      flush();
      blocks.push({ type: 'h', i, text: heading[1].replace(/\*\*/g, '') });
    } else if (/^\s*(-{3,}|_{3,}|\*{3,})\s*$/.test(line)) {
      flush();
      blocks.push({ type: 'hr', i });
    } else if (line.trim() === '') {
      flush();
    } else {
      flush();
      blocks.push({ type: 'p', i, text: line });
    }
  });
  flush();

  return (
    <div className="break-words space-y-2">
      {blocks.map((b, n) => {
        if (b.type === 'h') return <div key={n} className="font-semibold text-foreground pt-1">{inline(b.text, `h${n}`)}</div>;
        if (b.type === 'hr') return <hr key={n} className="border-border/70 my-1" />;
        if (b.type === 'ul') {
          return (
            <ul key={n} className="list-disc pl-5 space-y-1">
              {b.items.map((it) => <li key={it.i}>{inline(it.text, `u${it.i}`)}</li>)}
            </ul>
          );
        }
        if (b.type === 'ol') {
          return (
            <ol key={n} className="list-decimal pl-5 space-y-1">
              {b.items.map((it) => <li key={it.i}>{inline(it.text, `o${it.i}`)}</li>)}
            </ol>
          );
        }
        return <p key={n}>{inline(b.text, `p${n}`)}</p>;
      })}
    </div>
  );
}
