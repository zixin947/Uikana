import { lstat } from 'fs/promises'
import { basename, extname } from 'path'

export interface KnowledgeSourceSelection {
  path: string
  name: string
  size: number
  mediaType: string
}

export interface KnowledgeDialogResult {
  canceled: boolean
  filePaths: string[]
}

interface FileInspection {
  isFile: boolean
  isSymbolicLink: boolean
  size: number
}

export type InspectKnowledgePath = (filePath: string) => Promise<FileInspection>
export type OpenKnowledgeDialog = () => Promise<KnowledgeDialogResult>

export class KnowledgeSelectionError extends Error {}

const textLimitBytes = 10 * 1024 * 1024
const documentLimitBytes = 50 * 1024 * 1024

const mediaByExtension = new Map<string, string>([
  ['.txt', 'text/plain'],
  ['.text', 'text/plain'],
  ['.md', 'text/markdown'],
  ['.markdown', 'text/markdown'],
  ['.mdx', 'text/markdown'],
  ['.pdf', 'application/pdf'],
  ['.docx', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document']
])

const codeExtensions = new Set([
  '.c',
  '.cc',
  '.cpp',
  '.css',
  '.go',
  '.h',
  '.hpp',
  '.html',
  '.java',
  '.js',
  '.json',
  '.jsx',
  '.py',
  '.rs',
  '.sh',
  '.sql',
  '.toml',
  '.ts',
  '.tsx',
  '.vue',
  '.yaml',
  '.yml',
  '.zsh'
])

export const knowledgeDialogExtensions = [
  ...new Set([...mediaByExtension.keys(), ...codeExtensions])
]
  .map((extension) => extension.slice(1))
  .sort()

async function inspectKnowledgePath(filePath: string): Promise<FileInspection> {
  try {
    const metadata = await lstat(filePath)
    return {
      isFile: metadata.isFile(),
      isSymbolicLink: metadata.isSymbolicLink(),
      size: metadata.size
    }
  } catch {
    throw new KnowledgeSelectionError('无法读取所选文件的元数据。')
  }
}

function mediaTypeFor(filePath: string): string | null {
  const extension = extname(filePath).toLowerCase()
  return mediaByExtension.get(extension) ?? (codeExtensions.has(extension) ? 'text/plain' : null)
}

function fileSizeLimit(mediaType: string): number {
  return mediaType === 'application/pdf' || mediaType.includes('wordprocessingml')
    ? documentLimitBytes
    : textLimitBytes
}

export async function buildKnowledgeSelections(
  result: KnowledgeDialogResult,
  inspectPath: InspectKnowledgePath = inspectKnowledgePath
): Promise<KnowledgeSourceSelection[]> {
  if (result.canceled || result.filePaths.length === 0) return []

  const selections: KnowledgeSourceSelection[] = []
  for (const filePath of result.filePaths) {
    const mediaType = mediaTypeFor(filePath)
    if (mediaType === null) {
      throw new KnowledgeSelectionError('暂不支持所选文件类型。')
    }

    const metadata = await inspectPath(filePath)
    if (!metadata.isFile || metadata.isSymbolicLink) {
      throw new KnowledgeSelectionError('请选择普通文件，不能选择目录或符号链接。')
    }
    if (!Number.isSafeInteger(metadata.size) || metadata.size < 0) {
      throw new KnowledgeSelectionError('所选文件大小无效。')
    }
    if (metadata.size > fileSizeLimit(mediaType)) {
      throw new KnowledgeSelectionError(
        mediaType === 'application/pdf' || mediaType.includes('wordprocessingml')
          ? 'PDF 或 DOCX 文件不能超过 50 MiB。'
          : '文本、Markdown 或代码文件不能超过 10 MiB。'
      )
    }

    selections.push({
      path: filePath,
      name: basename(filePath).replace(/[\r\n]/g, ' '),
      size: metadata.size,
      mediaType
    })
  }
  return selections
}

export async function selectKnowledgeSources(
  openDialog: OpenKnowledgeDialog,
  inspectPath: InspectKnowledgePath = inspectKnowledgePath
): Promise<KnowledgeSourceSelection[]> {
  let result: KnowledgeDialogResult
  try {
    result = await openDialog()
  } catch {
    throw new KnowledgeSelectionError('无法打开文件选择器，请检查系统权限后重试。')
  }

  try {
    return await buildKnowledgeSelections(result, inspectPath)
  } catch (error) {
    if (error instanceof KnowledgeSelectionError) throw error
    throw new KnowledgeSelectionError('无法校验所选文件，请重新选择。')
  }
}
