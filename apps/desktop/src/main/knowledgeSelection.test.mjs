import assert from 'node:assert/strict'
import { mkdtemp, mkdir, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'

import { buildKnowledgeSelections, selectKnowledgeSources } from './knowledgeSelection.ts'

test('多选返回冻结的安全元数据形状', async () => {
  const root = await mkdtemp(join(tmpdir(), 'uikana-knowledge-'))
  const markdown = join(root, '说明.md')
  const pdf = join(root, 'manual.pdf')
  await writeFile(markdown, 'metadata-only')
  await writeFile(pdf, 'not-read-by-selector')

  const selections = await buildKnowledgeSelections({
    canceled: false,
    filePaths: [markdown, pdf]
  })

  assert.deepEqual(selections, [
    {
      path: markdown,
      name: '说明.md',
      size: 13,
      mediaType: 'text/markdown'
    },
    {
      path: pdf,
      name: 'manual.pdf',
      size: 20,
      mediaType: 'application/pdf'
    }
  ])
})

test('取消选择统一返回空数组', async () => {
  assert.deepEqual(
    await selectKnowledgeSources(async () => ({
      canceled: true,
      filePaths: ['/private/ignored.md']
    })),
    []
  )
})

test('原生对话框异常映射固定中文且不泄漏系统诊断', async () => {
  const privatePath = '/Users/example/Documents/private.md'
  await assert.rejects(
    selectKnowledgeSources(async () => {
      throw new Error(`EACCES TCC denied: ${privatePath}`)
    }),
    (error) => {
      assert.equal(error.message, '无法打开文件选择器，请检查系统权限后重试。')
      assert.equal(error.message.includes(privatePath), false)
      assert.equal(error.message.includes('EACCES'), false)
      assert.equal(error.message.includes('TCC'), false)
      return true
    }
  )
})

test('未知校验异常不会透传原始路径或错误码', async () => {
  const privatePath = '/Users/example/Documents/private.md'
  await assert.rejects(
    selectKnowledgeSources(
      async () => ({ canceled: false, filePaths: [privatePath] }),
      async () => {
        throw new Error(`EPERM private validation: ${privatePath}`)
      }
    ),
    (error) => {
      assert.equal(error.message, '无法校验所选文件，请重新选择。')
      assert.equal(error.message.includes(privatePath), false)
      assert.equal(error.message.includes('EPERM'), false)
      return true
    }
  )
})

test('目录、不支持类型与符号链接被安全拒绝且错误不含路径', async () => {
  const root = await mkdtemp(join(tmpdir(), 'uikana-knowledge-invalid-'))
  const directory = join(root, 'folder.md')
  const target = join(root, 'target.md')
  const link = join(root, 'link.md')
  await mkdir(directory)
  await writeFile(target, 'target')
  await symlink(target, link)

  for (const filePath of [directory, link, join(root, 'archive.zip')]) {
    await assert.rejects(
      buildKnowledgeSelections({ canceled: false, filePaths: [filePath] }),
      (error) => {
        assert.equal(error instanceof Error, true)
        assert.equal(error.message.includes(filePath), false)
        return true
      }
    )
  }
})

test('stat 失败与超限均返回固定中文错误且不泄漏路径', async () => {
  const privatePath = '/Users/example/Documents/private.md'
  await assert.rejects(
    buildKnowledgeSelections({ canceled: false, filePaths: [privatePath] }),
    (error) => {
      assert.equal(error.message, '无法读取所选文件的元数据。')
      assert.equal(error.message.includes(privatePath), false)
      return true
    }
  )

  await assert.rejects(
    buildKnowledgeSelections({ canceled: false, filePaths: ['/opaque/large.py'] }, async () => ({
      isFile: true,
      isSymbolicLink: false,
      size: 10 * 1024 * 1024 + 1
    })),
    /不能超过 10 MiB/
  )

  await assert.rejects(
    buildKnowledgeSelections({ canceled: false, filePaths: ['/opaque/large.pdf'] }, async () => ({
      isFile: true,
      isSymbolicLink: false,
      size: 50 * 1024 * 1024 + 1
    })),
    /不能超过 50 MiB/
  )
})
