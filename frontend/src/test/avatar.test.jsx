import React from 'react'
import { describe, it, expect, afterEach } from 'vitest'
import { render, cleanup } from '@testing-library/react'
import Avatar from '../components/Avatar'

afterEach(cleanup)

describe('Avatar picture address', () => {
  it('serves a locally stored photo through the API', () => {
    const { container } = render(<Avatar name="Jane Doe" profilePicture="/avatars/abc.jpg" />)
    expect(container.querySelector('img').getAttribute('src')).toBe('/api/avatars/abc.jpg')
  })
  it('uses a Cloudinary / S3 photo address as it is (it used to be glued onto /api and broke)', () => {
    const url = 'https://res.cloudinary.com/demo/image/upload/studypulse/avatars/x.jpg'
    const { container } = render(<Avatar name="Jane Doe" profilePicture={url} />)
    expect(container.querySelector('img').getAttribute('src')).toBe(url)
  })
  it('shows initials when there is no photo', () => {
    const { container } = render(<Avatar name="Jane Doe" />)
    expect(container.querySelector('img')).toBeNull()
    expect(container.textContent).toBe('JD')
  })
})
