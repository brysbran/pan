import { createRoot } from 'react-dom/client'
import { App } from './App'
import '@fontsource-variable/mona-sans/standard.css'
import '@fontsource-variable/oswald'
import './styles.css'

createRoot(document.getElementById('root')!).render(<App />)
