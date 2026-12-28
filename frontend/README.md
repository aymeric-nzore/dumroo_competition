# Frontend Next.js

Dashboard Next.js App Router pour consulter le résultat officiel, l’audit des données et interroger l’API en langage naturel.

## Configuration locale

```bash
npm install
cp .env.example .env.local
npm run dev
```

La seule variable publique nécessaire est `NEXT_PUBLIC_API_URL`. Pour une API locale, utilisez `http://localhost:8010`. Le script `npm run dev` sert le dashboard sur `http://localhost:3010`. Pour le point d’entrée Vercel du backend, incluez son préfixe `/api` dans l’URL.

Les secrets de backend restent exclusivement côté serveur et ne sont jamais référencés par le frontend.

## Vérification et déploiement

```bash
npm run build
```

Sur Vercel, créez un projet avec `frontend/` comme root directory et définissez `NEXT_PUBLIC_API_URL` dans les variables d’environnement du projet.
