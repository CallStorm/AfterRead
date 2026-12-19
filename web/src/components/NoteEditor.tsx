import { useEffect, useRef, type ReactNode } from 'react'
import { EditorContent, useEditor, type JSONContent, type Editor } from '@tiptap/react'
import { Attachments, ImageBlock, imageKeys, type UploadState } from './NoteImages'
import { imageUrl, Preview, Uploads } from '../features/reading/Uploads'
import Document from '@tiptap/extension-document'
import Paragraph from '@tiptap/extension-paragraph'
import Text from '@tiptap/extension-text'
import Bold from '@tiptap/extension-bold'
import Italic from '@tiptap/extension-italic'
import HardBreak from '@tiptap/extension-hard-break'
import Heading from '@tiptap/extension-heading'
import Blockquote from '@tiptap/extension-blockquote'
import { BulletList, OrderedList, ListItem } from '@tiptap/extension-list'
import { UndoRedo } from '@tiptap/extensions'

type Props = {
  label?: string
  initial?: JSONContent
  disabled: boolean
  change: (document: JSONContent, text: string) => void
  uploads?: UploadState
}

export function NoteEditor(props: Props) {
  const actions = useRef(props)
  actions.current = props
  function receive(files: File[], pos?: number, text?: string) {
    if (!files.length) return false
    if (!editor || actions.current.disabled || !actions.current.uploads) return true
    if (text) editor.view.dispatch(editor.state.tr.insertText(text))
    const keys = actions.current.uploads.add(files)
    const nodes = keys.map(key => ({ type: 'image', attrs: { asset_id: key } }))
    editor.chain().focus().insertContentAt(pos ?? editor.state.selection.from, nodes).run()
    return true
  }
  const editor: Editor | null = useEditor({
    injectCSS: false,
    extensions: [Document, Paragraph, Text, Bold, Italic, HardBreak, Heading.configure({ levels: [1, 2, 3] }),
      Blockquote, BulletList, OrderedList, ListItem, UndoRedo, ImageBlock],
    content: props.initial,
    editorProps: {
      attributes: { role: 'textbox', 'aria-multiline': 'true', 'aria-label': props.label ?? '笔记正文', class: 'prose' },
      handlePaste(_, event) {
        return receive(Array.from(event.clipboardData?.files ?? []), undefined, event.clipboardData?.getData('text/plain'))
      },
      handleDrop(view, event) {
        const pos = view.posAtCoords({ left: event.clientX, top: event.clientY })?.pos
        return receive(Array.from(event.dataTransfer?.files ?? []), pos)
      },
    },
    onUpdate: ({ editor }) => actions.current.change(editor.getJSON(), editor.getText()),
  })
  useEffect(() => { editor?.setEditable(!props.disabled, false) }, [editor, props.disabled])

  const uploads = props.uploads
  const keys = new Set(imageKeys(editor?.getJSON()))
  const visible = uploads?.rows.filter(row => keys.has(row.key))
  useEffect(() => {
    if (!editor || !uploads) return
    const transaction = editor.state.tr
    editor.state.doc.descendants((node, pos) => {
      if (node.type.name === 'image' && !uploads.rows.some(r => r.key === node.attrs.asset_id)) {
        const at = transaction.mapping.map(pos)
        transaction.delete(at, at + node.nodeSize)
      }
    })
    if (transaction.docChanged) editor.view.dispatch(transaction.setMeta('addToHistory', false))
  }, [editor, uploads?.rows])

  return <Attachments.Provider value={uploads?.rows ?? []}>
    <div className="notepad">
    <EditorContent editor={editor} />
    {editor && <details>
      <summary>文字格式</summary>
      <div className="line">
        <button type="button" className="quiet" onClick={() => editor.chain().focus().toggleBold().run()}>加粗</button>
        <button type="button" className="quiet" onClick={() => editor.chain().focus().toggleItalic().run()}>斜体</button>
        <button type="button" className="quiet" onClick={() => editor.chain().focus().toggleHeading({ level: 2 }).run()}>标题</button>
        <button type="button" className="quiet" onClick={() => editor.chain().focus().toggleBlockquote().run()}>引用</button>
        <button type="button" className="quiet" onClick={() => editor.chain().focus().toggleBulletList().run()}>列表</button>
        <button type="button" className="quiet" onClick={() => editor.chain().focus().undo().run()}>撤销</button>
      </div>
    </details>}
    </div>
    {uploads && visible && <Uploads uploads={{ ...uploads, rows: visible }} disabled={props.disabled} insert={files => receive(files)} />}
  </Attachments.Provider>
}

// Render only supported nodes. Never interpret stored text as HTML.
export function DocumentView({ doc }: { doc: JSONContent }) {
  function render(node: JSONContent, index: number): ReactNode {
    const children = node.content?.map(render)
    switch (node.type) {
      case 'text': {
        let body: ReactNode = node.text
        for (const mark of node.marks ?? []) {
          if (mark.type === 'bold') body = <strong>{body}</strong>
          if (mark.type === 'italic') body = <em>{body}</em>
        }
        return <span key={index}>{body}</span>
      }
      case 'paragraph': return <p key={index}>{children ?? <br />}</p>
      case 'hardBreak': return <br key={index} />
      case 'image': {
        const src = imageUrl(node.attrs?.asset_id)
        return <a key={index} className="embedded" href={src} target="_blank" rel="noreferrer">
          <Preview id={node.attrs?.asset_id} alt={'查看原图 ' + (index + 1)} />
        </a>
      }
      case 'heading': return <div key={index} role="heading" aria-level={node.attrs?.level}>{children}</div>
      case 'blockquote': return <blockquote key={index}>{children}</blockquote>
      case 'bulletList': return <ul key={index}>{children}</ul>
      case 'orderedList': return <ol key={index} start={node.attrs?.start}>{children}</ol>
      case 'listItem': return <li key={index}>{children}</li>
      default: return children
    }
  }
  return <div className="prose">{render(doc, 0)}</div>
}
