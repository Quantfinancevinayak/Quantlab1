import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'
import Landing from './Landing'
import './styles.css'
const Page = window.location.pathname === '/app' || window.location.pathname.startsWith('/app/') ? App : Landing
ReactDOM.createRoot(document.getElementById('root')!).render(<React.StrictMode><Page /></React.StrictMode>)
