import { createContext, useContext } from 'react'
import { Node, NodeViewWrapper, ReactNodeViewRenderer, type JSONContent, type NodeViewProps } from '@tiptap/react'
import { imageUrl, type useUploads } from '../features/reading/Uploads'

export type UploadState = ReturnType<typeof useUploads>
export const Attachments = createContext<UploadState['rows']>([])

function Picture({ node }: NodeViewProps) {
  const row = useContext(Attachments).find(item => item.key === node.attrs.asset_id)
  return <NodeViewWrapper className="embedded" contentEditable={false}>
    {row?.state === 'ready' && row.id ? <img src={imageUrl(row.id)} alt="书页截图" />
      : <small>{row?.state === 'saving' ? '上传中…' : '图片未保存'}</small>}
  </NodeViewWrapper>
}

export const ImageBlock = Node.create({
  name: 'image', group: 'block', atom: true, draggable: true,
  addAttributes: () => ({ asset_id: { default: null } }),
  renderHTML: () => ['span', '书页截图'],
  addNodeView: () => ReactNodeViewRenderer(Picture),
})

function imageNode(key: string): JSONContent {
  return { type: 'image', attrs: { asset_id: key } }
}

export function imageKeys(node?: JSONContent): string[] {
  if (node?.type === 'image') return [node.attrs?.asset_id]
  return node?.content?.flatMap(imageKeys) ?? []
}

export function withImages(doc?: JSONContent, ids: string[] = []) {
  const embedded = new Set(imageKeys(doc))
  const extra = ids.filter(id => !embedded.has(id))
  if (!extra.length) return doc
  return { type: 'doc', content: [...(doc?.content ?? []), ...extra.map(imageNode), { type: 'paragraph' }] }
}

// Editor keys stay stable across retries. Only committed server IDs leave the browser.
export function snapshot(doc: JSONContent | undefined, rows: UploadState['rows']) {
  const ids = new Set<string>()
  function visit(node: JSONContent): JSONContent[] {
    if (node.type === 'image') {
      const row = rows.find(item => item.key === node.attrs?.asset_id)
      if (!row?.id || row.state !== 'ready' || ids.has(row.id)) return []
      ids.add(row.id)
      return [imageNode(row.id)]
    }
    if (!node.content) return [node]
    const content = node.content.flatMap(visit)
    if (!content.length && node.type === 'blockquote') return []
    return [{ ...node, content }]
  }
  return { doc: doc ? visit(doc)[0] : undefined, ids: [...ids] }
}
