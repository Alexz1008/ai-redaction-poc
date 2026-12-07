import { HttpClient } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { firstValueFrom } from 'rxjs';

@Injectable({ providedIn: 'root' })
export class ApiConfig {
  private readonly http = inject(HttpClient);
  apiBaseUrl = '/api';
  devAuthBypass = false;

  async load(): Promise<void> {
    const config = await firstValueFrom(this.http.get<unknown>('/config.json'));
    if (
      typeof config !== 'object' ||
      config === null ||
      !('apiBaseUrl' in config) ||
      typeof config.apiBaseUrl !== 'string'
    ) {
      throw new Error('config.json must define an apiBaseUrl string.');
    }

    const url = config.apiBaseUrl.replace(/\/+$/, '');
    if (url !== '/api') {
      const parsed = new URL(url);
      if (!['http:', 'https:'].includes(parsed.protocol) || parsed.search || parsed.hash) {
        throw new Error('apiBaseUrl must be /api or an HTTP(S) URL without a query or fragment.');
      }
    }
    this.apiBaseUrl = url;
    if ('devAuthBypass' in config && typeof config.devAuthBypass !== 'boolean') {
      throw new Error('devAuthBypass must be a boolean.');
    }
    if ('devAuthBypass' in config && config.devAuthBypass === true) {
      const localHosts = new Set(['localhost', '127.0.0.1', '[::1]']);
      if (
        !localHosts.has(location.hostname) ||
        !localHosts.has(new URL(url, location.href).hostname)
      ) {
        throw new Error('Development authentication bypass requires a local frontend and API.');
      }
      this.devAuthBypass = true;
      return;
    }
    this.devAuthBypass = false;
  }
}
