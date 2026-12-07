import { HttpClient, HttpErrorResponse, HttpHeaders } from '@angular/common/http';
import { inject, Injectable, signal } from '@angular/core';
import { firstValueFrom } from 'rxjs';
import { ApiConfig } from './api-config';

export interface AuthAccount {
  username: string;
}

interface EasyAuthSession {
  username: string;
  accessToken: string;
  expiresOn: number;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

@Injectable({ providedIn: 'root' })
export class Auth {
  private readonly config = inject(ApiConfig);
  private readonly http = inject(HttpClient);
  private session: EasyAuthSession | null = null;
  private refreshing: Promise<void> | undefined;
  readonly account = signal<AuthAccount | null>(null);
  readonly configured = signal(false);
  readonly devBypass = signal(false);

  async initialize(): Promise<void> {
    if (this.config.devAuthBypass) {
      this.devBypass.set(true);
      this.configured.set(true);
      return;
    }
    await this.loadSession();
    this.configured.set(true);
  }

  async signIn(): Promise<void> {
    const url = new URL('/.auth/login/aad', location.origin);
    url.searchParams.set('post_login_redirect_uri', location.origin);
    location.assign(url.href);
  }

  async signOut(): Promise<void> {
    this.setSession(null);
    const url = new URL('/.auth/logout', location.origin);
    url.searchParams.set('post_logout_redirect_uri', location.origin);
    location.assign(url.href);
  }

  async headers(): Promise<HttpHeaders> {
    if (this.devBypass()) {
      return new HttpHeaders();
    }
    if (!this.session) {
      throw new Error('Sign in before uploading or downloading documents.');
    }
    if (this.session.expiresOn <= Date.now() + 60_000) {
      this.refreshing ??= this.refreshSession().finally(() => {
        this.refreshing = undefined;
      });
      await this.refreshing;
    }
    const session = this.session;
    if (!session || session.expiresOn <= Date.now()) {
      throw new Error('Sign-in needs to be renewed. Please sign out and sign in again.');
    }
    return new HttpHeaders({ Authorization: `Bearer ${session.accessToken}` });
  }

  private async loadSession(): Promise<void> {
    let response: unknown;
    try {
      response = await firstValueFrom(
        this.http.get<unknown>('/.auth/me', { headers: { 'Cache-Control': 'no-cache' } }),
      );
    } catch (error: unknown) {
      if (error instanceof HttpErrorResponse && error.status === 401) {
        this.setSession(null);
        return;
      }
      throw error;
    }
    if (!Array.isArray(response)) {
      throw new Error(
        'Easy Auth is unavailable. Enable Microsoft authentication on the frontend App Service.',
      );
    }
    if (response.length === 0) {
      this.setSession(null);
      return;
    }
    const provider = response.filter(isRecord).find((entry) => entry['provider_name'] === 'aad');
    if (!provider || typeof provider['user_id'] !== 'string' || !provider['user_id']) {
      throw new Error('Easy Auth did not return a Microsoft user session.');
    }
    if (typeof provider['access_token'] !== 'string' || !provider['access_token']) {
      throw new Error(
        'Easy Auth did not supply an API access token. Enable its token store, configure a client credential and request the backend access_as_user scope.',
      );
    }
    const expiresOn =
      typeof provider['expires_on'] === 'string' ? Date.parse(provider['expires_on']) : NaN;
    if (!Number.isFinite(expiresOn)) {
      throw new Error('Easy Auth did not supply a valid API token expiration.');
    }
    this.setSession({
      username: provider['user_id'],
      accessToken: provider['access_token'],
      expiresOn,
    });
  }

  private async refreshSession(): Promise<void> {
    try {
      await firstValueFrom(
        this.http.get('/.auth/refresh', {
          responseType: 'text',
          headers: { 'Cache-Control': 'no-cache' },
        }),
      );
    } catch (error: unknown) {
      if (error instanceof HttpErrorResponse && [401, 403].includes(error.status)) {
        this.setSession(null);
        throw new Error('Sign-in needs to be renewed. Please sign in again.');
      }
      throw error;
    }
    await this.loadSession();
  }

  private setSession(session: EasyAuthSession | null): void {
    this.session = session;
    this.account.set(session ? { username: session.username } : null);
  }
}
