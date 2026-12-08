/*
 * Entry point: mounts <App /> into #root in React StrictMode and loads the global stylesheet.
 */
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { loadUseCase } from './usecase'

// The use-case pack's names, words and theme first: every screen reads them.
loadUseCase().finally(() => {
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <App />
    </StrictMode>,
  )
})
