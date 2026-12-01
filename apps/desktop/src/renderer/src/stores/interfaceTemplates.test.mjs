/* eslint-disable @typescript-eslint/explicit-function-return-type */
import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'
import { parse, compileTemplate } from '@vue/compiler-sfc'

function components(directory) {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const path = join(directory, entry.name)
    if (entry.isDirectory()) return components(path)
    return path.endsWith('.vue') ? [path] : []
  })
}

test('格式化后的全部 Vue 模板可由生产编译器解析', () => {
  const root = fileURLToPath(new URL('../', import.meta.url))
  for (const filename of components(root)) {
    const { descriptor, errors } = parse(readFileSync(filename, 'utf8'), { filename })
    assert.deepEqual(errors, [], filename)
    if (!descriptor.template) continue
    const result = compileTemplate({
      source: descriptor.template.content,
      filename,
      id: 'template-test'
    })
    assert.deepEqual(result.errors, [], filename)
  }
})
