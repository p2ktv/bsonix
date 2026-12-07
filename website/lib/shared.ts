import { createGetUrl } from 'fumadocs-core/source';

export const appName = 'bsonix';
export const siteUrl = process.env.NEXT_PUBLIC_SITE_URL ?? 'https://bsonix.automod.xyz';
export const description =
  'A fully typed async ODM for MongoDB, built on PyMongo’s native asyncio client.';
export const docsRoute = '/docs';
export const docsImageRoute = '/og/docs';

export const gitConfig = {
  user: 'p2ktv',
  repo: 'bsonix',
  branch: 'main',
};

export const githubUrl = `https://github.com/${gitConfig.user}/${gitConfig.repo}`;

const getImageUrl = createGetUrl(docsImageRoute);

export function getPageImageUrl(page: { slugs: string[]; locale?: string }) {
  const segments = [...page.slugs, 'image.png'];

  return { segments, url: getImageUrl(segments, page.locale) };
}
