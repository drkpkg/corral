import { bootstrapApplication } from '@angular/platform-browser';

import { App } from './app/app';
import { appConfig } from './app/app.config';
import { lang } from './app/core/i18n';

document.documentElement.lang = lang();

bootstrapApplication(App, appConfig).catch((error) => console.error(error));
