/// <reference types="vite/client" />

export const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL || 'https://nextplay-gamerec-func.azurewebsites.net'
).replace(/\/+$/, '');
