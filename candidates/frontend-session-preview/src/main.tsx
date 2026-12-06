import React from 'react'
import ReactDOM from 'react-dom/client'
import { createBrowserRouter, RouterProvider } from 'react-router'
import { ScenarioProvider } from './features/account/ScenarioContext'
import App from './App'
import './styles.css'

const router = createBrowserRouter([{ path: '*', element: <ScenarioProvider><App /></ScenarioProvider> }])

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode><RouterProvider router={router} /></React.StrictMode>,
)
