import assert from 'node:assert/strict'
import { test } from 'node:test'
import { sessionMark } from './sessionMark.ts'

test('流或后台活动结束不代表完成，取消和失败保留各自的终态', () => {
  assert.equal(sessionMark(undefined, false, 0), 'idle')
  assert.equal(sessionMark(undefined, true, 0), 'running')
  assert.equal(sessionMark('completed', true, 0), 'running')
  assert.equal(sessionMark('completed', false, 0), 'completed')
  assert.equal(sessionMark('failed', false, 0), 'failed')
  assert.equal(sessionMark('cancelled', false, 0), 'stopped')
  assert.equal(sessionMark('interrupted', false, 0), 'stopped')
  assert.equal(sessionMark('paused', false, 0), 'paused')
  assert.equal(sessionMark('running', true, 1), 'blocked')
})
