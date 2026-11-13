import React from 'react'

// Without a boundary, any exception thrown while rendering unmounts the whole
// React tree and the user is left with a blank white page and no way back.
export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props)
    this.state = { error: null }
  }

  static getDerivedStateFromError(error) {
    return { error }
  }

  componentDidCatch(error, info) {
    // Surface in the console (and any attached error tracker) for debugging.
    console.error('Unhandled UI error:', error, info?.componentStack)
  }

  render() {
    if (!this.state.error) return this.props.children
    return (
      <div role="alert" style={{ maxWidth: 520, margin: '15vh auto', padding: 24, textAlign: 'center' }}>
        <h2>Something went wrong</h2>
        <p style={{ color: 'var(--text-secondary, #666)' }}>
          The page hit an unexpected error. Your data is safe. Reloading usually fixes it.
        </p>
        <button className="btn btn-primary" onClick={() => window.location.reload()}>Reload page</button>{' '}
        <a className="btn btn-secondary" href="/">Go to home</a>
      </div>
    )
  }
}
