import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';
import en from './locales/en.json';

export const defaultNS = 'translation';
export const resources = {
  en: {
    translation: en,
  },
} as const;

const storedLang = (() => {
  try {
    return window.localStorage.getItem('ns.language') || 'en';
  } catch {
    return 'en';
  }
})();

i18n.use(initReactI18next).init({
  resources,
  lng: storedLang,
  fallbackLng: 'en',
  defaultNS,
  interpolation: {
    escapeValue: false, // React already escapes values
  },
});

export function changeLanguage(lang: string): Promise<void> {
  try {
    window.localStorage.setItem('ns.language', lang);
  } catch {
    // ignore
  }
  return i18n.changeLanguage(lang).then(() => {});
}

export default i18n;
