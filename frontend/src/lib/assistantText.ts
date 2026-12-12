/** Normalize legacy escaped messages before safe Markdown rendering. */
export function formatAssistant(value:string) {
  let text = value.split('\n\nEvidence:')[0]
  if (text.startsWith('"') && text.endsWith('"')) {
    try { const decoded:unknown = JSON.parse(text); if(typeof decoded==='string') text=decoded } catch { /* Legacy plain text */ }
  }
  return text.split(/(```[\s\S]*?```|`[^`\n]*`)/).map((segment,index)=>{
    if(index%2) return segment
    let cleaned=segment.replace(/&(?:#x([0-9a-f]+)|#(\d+)|(amp|lt|gt|quot|apos|nbsp));/gi,(_,hex,decimal,name)=>{
      if(name) return ({amp:'&',lt:'<',gt:'>',quot:'"',apos:"'",nbsp:' '} as Record<string,string>)[name.toLowerCase()]
      const point=parseInt(hex??decimal,hex?16:10)
      return point>0&&point<=0x10ffff&&!(point>=0xd800&&point<=0xdfff)?String.fromCodePoint(point):''
    })
    if (!cleaned.includes('\n')&&cleaned.includes('\\n')) cleaned=cleaned.replace(/\\r?\\n|\\n/g,'\n')
    return cleaned.replace(/\\([#*_[\]()])/g,'$1').replace(/\bEV-[a-f0-9]{20}\b/g,'source record')
  }).join('')
}

