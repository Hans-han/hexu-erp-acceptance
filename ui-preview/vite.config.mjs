import {defineConfig} from 'vite'
import react from '@vitejs/plugin-react'
import {fileURLToPath} from 'node:url'

const src=name=>fileURLToPath(new URL('./src/'+name,import.meta.url))
export default defineConfig(({mode})=>{
  const fixture=mode==='regression'
  return {
    base:'/api/ui-preview/',
    plugins:[react(),fixture&&{name:'isolated-test-browser',transformIndexHtml:{order:'pre',handler:html=>html.replace('/src/main.jsx','/tests/fixture.jsx')}}],
    resolve:{alias:fixture?{}:{
      './model.js':src('liveModel.js'),
      './reporting.js':src('liveReporting.js'),
      './Overview.jsx':src('LiveOverview.jsx'),
    }},
    build:{outDir:fixture?'test-build':'web',sourcemap:false},
    server:{host:'127.0.0.1'},
    preview:{host:'127.0.0.1'}
  }
})
