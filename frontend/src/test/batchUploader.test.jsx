import React from 'react'
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest'
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/react'

const postSpy = vi.fn()
vi.mock('../api/client', () => ({ default: { post: (...a) => postSpy(...a), get: vi.fn() }, API_URL: '/api' }))
vi.mock('../context/ToastContext', () => ({ useToast: () => ({ showToast: vi.fn() }), extractErrorMessage: (e) => e?.response?.data?.error || 'failed' }))
import BatchUploader from '../components/BatchUploader'

const file = (name, size = 100) => new File([new Uint8Array(size)], name, { type: 'application/pdf' })
const choose = (files) => fireEvent.change(screen.getByLabelText(/choose/i), { target: { files } })

beforeEach(() => postSpy.mockReset())
afterEach(cleanup)

describe('BatchUploader', () => {
  it('uploads several files one after another and marks each as done', async () => {
    postSpy.mockResolvedValue({ data: { compression: { compressed: true, original: 4194304, stored: 1048576 } } })
    const onUploaded = vi.fn()
    render(<BatchUploader topicId={7} onUploaded={onUploaded} />)
    choose([file('a.pdf'), file('b.pdf'), file('c.pdf')])
    expect(screen.getByText(/3 files chosen/i)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /upload 3 files/i }))
    await waitFor(() => expect(onUploaded).toHaveBeenCalled())
    expect(postSpy).toHaveBeenCalledTimes(3)
    expect(postSpy.mock.calls.map((c) => c[0])).toEqual(Array(3).fill('/topics/7/upload'))
    expect(screen.getAllByText(/compressed 4.0 MB → 1.0 MB/)).toHaveLength(3)
  })

  it('marks a past paper as one and sends the exam year', async () => {
    postSpy.mockResolvedValue({ data: {} })
    render(<BatchUploader topicId={7} kind="past_paper" examYear="2023" />)
    choose([file('paper.pdf')])
    fireEvent.click(screen.getByRole('button', { name: /upload/i }))
    await waitFor(() => expect(postSpy).toHaveBeenCalled())
    const fd = postSpy.mock.calls[0][1]
    expect(fd.get('kind')).toBe('past_paper'); expect(fd.get('exam_year')).toBe('2023')
  })

  it('stops at the free upload limit and says which files were not sent', async () => {
    postSpy.mockResolvedValueOnce({ data: {} }).mockRejectedValueOnce({ response: { status: 402, data: { upgrade_required: true, error: 'limit' } } })
    render(<BatchUploader topicId={7} />)
    choose([file('a.pdf'), file('b.pdf'), file('c.pdf')])
    fireEvent.click(screen.getByRole('button', { name: /upload 3 files/i }))
    await waitFor(() => expect(screen.getByText(/Not uploaded: free upload limit/i)).toBeInTheDocument())
    expect(postSpy).toHaveBeenCalledTimes(2)                       // the third was never attempted
  })

  it('keeps going when one file fails for its own reason', async () => {
    postSpy.mockRejectedValueOnce({ response: { status: 400, data: { error: 'Unsupported file.' } } }).mockResolvedValueOnce({ data: {} })
    render(<BatchUploader topicId={7} />)
    choose([file('bad.exe'), file('good.pdf')])
    fireEvent.click(screen.getByRole('button', { name: /upload 2 files/i }))
    await waitFor(() => expect(postSpy).toHaveBeenCalledTimes(2))
    expect(await screen.findByText(/Unsupported file\./)).toBeInTheDocument()
  })

  it('keeps only the first 10 files', () => {
    render(<BatchUploader topicId={7} />)
    choose(Array.from({ length: 13 }, (_, i) => file(`f${i}.pdf`)))
    expect(screen.getByText(/10 files chosen/i)).toBeInTheDocument()
  })
})
