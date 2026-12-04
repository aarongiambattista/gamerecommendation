import { defineConfig, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';
import { createRequire } from 'node:module';
import path from 'node:path';
import type { IncomingMessage, ServerResponse } from 'node:http';

const require = createRequire(import.meta.url);

function localSwaApiPlugin(): Plugin {
  const attachMiddleware = (middlewares: {
    use: (fn: (req: IncomingMessage, res: ServerResponse, next: () => void) => void) => void;
  }) => {
    middlewares.use(async (req, res, next) => {
      if (!req.url?.startsWith('/api/')) {
        return next();
      }
      const parsed = new URL(req.url, 'http://localhost');
      const route = parsed.pathname.replace(/^\/api\//, '').replace(/\/$/, '');
      const handlerMap: Record<string, string> = {
        'steam/import': path.resolve(process.cwd(), 'api/steam-import/index.js'),
        'steam-search': path.resolve(process.cwd(), 'api/steam-search/index.js'),
        bgg: path.resolve(process.cwd(), 'api/bgg/index.js'),
        igdb: path.resolve(process.cwd(), 'api/igdb/index.js'),
      };
      const handlerPath = handlerMap[route];
      if (!handlerPath) {
        return next();
      }

      try {
        delete require.cache[require.resolve(handlerPath)];
        const handler = require(handlerPath);

        const chunks: Buffer[] = [];
        for await (const chunk of req) {
          chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
        }
        const rawBody = Buffer.concat(chunks).toString('utf8');
        let parsedBody: unknown = undefined;
        if (rawBody) {
          try {
            parsedBody = JSON.parse(rawBody);
          } catch {
            parsedBody = rawBody;
          }
        }

        const query: Record<string, string> = {};
        parsed.searchParams.forEach((v, k) => {
          query[k] = v;
        });

        const context: { res?: { status?: number; headers?: Record<string, string>; body?: unknown }; log: typeof console.log } = {
          log: Object.assign((...args: unknown[]) => console.log('[api]', ...args), {
            error: (...args: unknown[]) => console.error('[api:err]', ...args),
            warn: (...args: unknown[]) => console.warn('[api:warn]', ...args),
            info: (...args: unknown[]) => console.info('[api:info]', ...args),
          }),
        };

        await handler(context, {
          method: req.method || 'GET',
          url: req.url,
          headers: req.headers,
          query,
          body: parsedBody,
          rawBody,
        });

        const response = context.res || { status: 200, body: {} };
        res.statusCode = response.status || 200;
        const headers = response.headers || { 'Content-Type': 'application/json' };
        for (const [k, v] of Object.entries(headers)) {
          res.setHeader(k, v);
        }
        const payload =
          typeof response.body === 'string' ? response.body : JSON.stringify(response.body ?? {});
        res.end(payload);
      } catch (err) {
        res.statusCode = 500;
        res.setHeader('Content-Type', 'application/json');
        res.end(JSON.stringify({ error: err instanceof Error ? err.message : 'Internal API error' }));
      }
    });
  };

  return {
    name: 'local-swa-api',
    configureServer(server) {
      attachMiddleware(server.middlewares);
    },
    configurePreviewServer(server) {
      attachMiddleware(server.middlewares);
    },
  };
}

export default defineConfig({
  plugins: [react(), localSwaApiPlugin()],
  build: {
    outDir: 'dist',
    sourcemap: false,
  },
});
