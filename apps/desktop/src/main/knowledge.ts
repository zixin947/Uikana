import { BrowserWindow, dialog, ipcMain } from 'electron'
import type { OpenDialogOptions } from 'electron'
import {
  knowledgeDialogExtensions,
  KnowledgeSelectionError,
  selectKnowledgeSources
} from './knowledgeSelection'
import type { KnowledgeSourceSelection } from './knowledgeSelection'

const dialogOptions: OpenDialogOptions = {
  title: '选择知识来源',
  buttonLabel: '添加到知识库',
  properties: ['openFile', 'multiSelections'],
  filters: [
    {
      name: '文本、代码、PDF 和 DOCX',
      extensions: knowledgeDialogExtensions
    }
  ]
}

async function selectKnowledgeFiles(
  parentWindow: BrowserWindow | null
): Promise<KnowledgeSourceSelection[]> {
  return selectKnowledgeSources(() =>
    parentWindow
      ? dialog.showOpenDialog(parentWindow, dialogOptions)
      : dialog.showOpenDialog(dialogOptions)
  )
}

export function registerKnowledgeIpc(): void {
  ipcMain.handle('knowledge:select-files', async (event) => {
    try {
      return await selectKnowledgeFiles(BrowserWindow.fromWebContents(event.sender))
    } catch (error) {
      if (error instanceof KnowledgeSelectionError) throw new Error(error.message)
      throw new Error('选择知识来源失败。')
    }
  })
}
