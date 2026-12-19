import { useEffect, useRef, type ReactNode } from 'react'
import { EditorContent, useEditor, type JSONContent } from '@tiptap/react'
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
  initial?: JSONContent
  disabled: boolean
  change: (document: JSONContent, text: string) => void
  attach: (files: File[]) => void
}

export function NoteEditor(props: Props) {
  const actions = useRef(props)
  actions.current = props
  function receive(data: DataTransfer | null) {
    const files = Array.from(data?.files ?? [])
    if (!files.length) return false
    if (!actions.current.disabled) actions.current.attach(files)
    return true
  }
  const editor = useEditor({
    injectCSS: false,
    extensions: [Document, Paragraph, Text, Bold, Italic, HardBreak, Heading.configure({ levels: [1, 2, 3] }),
      Blockquote, BulletList, OrderedList, ListItem, UndoRedo],
    content: props.initial,
    editorProps: {
      attributes: { role: 'textbox', 'aria-multiline': 'true', 'aria-label': '笔记正文', class: 'prose' },
      handlePaste(view, event) {
        if (!receive(event.clipboardData)) return false
        const text = event.clipboardData?.getData('text/plain')
        if (text && !actions.current.disabled) view.dispatch(view.state.tr.insertText(text))
        return true
      },
      handleDrop: (_, event) => receive(event.dataTransfer),
    },
    onUpdate: ({ editor }) => actions.current.change(editor.getJSON(), editor.getText()),
  })
  useEffect(() => { editor?.setEditable(!props.disabled, false) }, [editor, props.disabled])

  return <div className="notepad">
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
