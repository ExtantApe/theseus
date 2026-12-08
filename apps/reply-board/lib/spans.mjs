// A small JSON reader that remembers where each value sits in the text, so the board can
// change a few values and leave every other byte of a feed file exactly as it was.
// It only accepts what JSON.parse accepts, and it refuses duplicate keys, because a file
// with two "done" keys could mean two different things to two different readers.

export class SpanError extends Error {}

const WS = new Set([' ', '\t', '\n', '\r'])

export function parseWithSpans (text) {
  JSON.parse(text) // the standard parser decides validity; ours only adds positions
  let i = 0
  const skip = () => { while (i < text.length && WS.has(text[i])) i++ }
  const value = () => {
    skip()
    const start = i
    const c = text[i]
    if (c === '{') {
      i++
      const members = []
      const seen = new Set()
      skip()
      if (text[i] === '}') { i++; return { kind: 'object', start, end: i, members } }
      for (;;) {
        skip()
        const keyNode = value()
        if (keyNode.kind !== 'string') throw new SpanError('object key is not a string')
        if (seen.has(keyNode.value)) throw new SpanError(`the key "${keyNode.value}" appears twice`)
        seen.add(keyNode.value)
        skip()
        i++ // the colon
        const node = value()
        members.push({ key: keyNode.value, keyStart: keyNode.start, node })
        skip()
        if (text[i] === ',') { i++; continue }
        i++ // the closing brace
        return { kind: 'object', start, end: i, members }
      }
    }
    if (c === '[') {
      i++
      const items = []
      skip()
      if (text[i] === ']') { i++; return { kind: 'array', start, end: i, items } }
      for (;;) {
        items.push(value())
        skip()
        if (text[i] === ',') { i++; continue }
        i++
        return { kind: 'array', start, end: i, items }
      }
    }
    if (c === '"') {
      i++
      while (text[i] !== '"') i += text[i] === '\\' ? 2 : 1
      i++
      return { kind: 'string', start, end: i, value: JSON.parse(text.slice(start, i)) }
    }
    while (i < text.length && !WS.has(text[i]) && !',]}'.includes(text[i])) i++
    return { kind: 'literal', start, end: i, value: JSON.parse(text.slice(start, i)) }
  }
  const root = value()
  return root
}

export function member (node, key) {
  if (!node || node.kind !== 'object') return undefined
  return node.members.find(m => m.key === key)?.node
}

// Edits are { node, json } to replace a value, or { object, key, json } to add a key that
// isn't there yet. They're applied from the end of the text backwards, so earlier
// positions stay right.
export function applyEdits (text, edits) {
  const ops = edits.map(e => {
    if (e.node) return { at: e.node.start, end: e.node.end, insert: e.json }
    const obj = e.object
    const last = obj.members[obj.members.length - 1]
    const at = last ? last.node.end : obj.start + 1
    const sep = last ? ', ' : ''
    return { at, end: at, insert: `${sep}${JSON.stringify(e.key)}: ${e.json}` }
  })
  ops.sort((a, b) => b.at - a.at)
  for (let k = 1; k < ops.length; k++) {
    if (ops[k].end > ops[k - 1].at) throw new SpanError('edits overlap')
  }
  let out = text
  for (const op of ops) out = out.slice(0, op.at) + op.insert + out.slice(op.end)
  return out
}
