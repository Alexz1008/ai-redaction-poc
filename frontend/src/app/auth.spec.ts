import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { ApiConfig } from './api-config';
import { Auth } from './auth';

describe('App Service authentication', () => {
  let auth: Auth;
  let http: HttpTestingController;
  let navigate: ReturnType<typeof vi.fn>;

  function provider(overrides: Record<string, unknown> = {}) {
    return {
      provider_name: 'aad',
      user_id: 'test@example.com',
      access_token: 'backend-access-token',
      id_token: 'not-an-api-token',
      expires_on: new Date(Date.now() + 3600_000).toISOString(),
      ...overrides,
    };
  }

  async function initialize(response: object = [provider()]): Promise<void> {
    const initialized = auth.initialize();
    const request = http.expectOne('/.auth/me');
    expect(request.request.method).toBe('GET');
    request.flush(response);
    await initialized;
  }

  beforeEach(() => {
    vi.useFakeTimers();
    navigate = vi.fn();
    vi.stubGlobal('location', { origin: 'https://frontend.example', assign: navigate });
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    auth = TestBed.inject(Auth);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    http.verify();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('uses the Easy Auth access token, never the ID token, for API calls', async () => {
    await initialize();
    expect(auth.configured()).toBe(true);
    expect(auth.account()?.username).toBe('test@example.com');
    expect((await auth.headers()).get('Authorization')).toBe('Bearer backend-access-token');
    expect((await auth.headers()).get('Authorization')).toBe('Bearer backend-access-token');
    http.expectNone('/.auth/me');
    expect(sessionStorage.length).toBe(0);
    expect(localStorage.length).toBe(0);
  });

  it('offers sign-in for an empty session and rejects API access', async () => {
    await initialize([]);
    expect(auth.configured()).toBe(true);
    expect(auth.account()).toBeNull();
    await expect(auth.headers()).rejects.toThrow('Sign in before uploading');
  });

  it('treats a 401 from the session endpoint as signed out', async () => {
    const initialized = auth.initialize();
    http.expectOne('/.auth/me').flush(null, { status: 401, statusText: 'Unauthorized' });
    await initialized;
    expect(auth.configured()).toBe(true);
    expect(auth.account()).toBeNull();
  });

  it('uses same-origin Easy Auth endpoints for sign-in and sign-out', async () => {
    await initialize();
    await auth.signIn();
    expect(navigate).toHaveBeenLastCalledWith(
      'https://frontend.example/.auth/login/aad?post_login_redirect_uri=https%3A%2F%2Ffrontend.example',
    );
    await auth.signOut();
    expect(navigate).toHaveBeenLastCalledWith(
      'https://frontend.example/.auth/logout?post_logout_redirect_uri=https%3A%2F%2Ffrontend.example',
    );
    expect(auth.account()).toBeNull();
    await expect(auth.headers()).rejects.toThrow('Sign in before uploading');
  });

  it('refreshes expiring tokens once for concurrent API calls and rereads the token store', async () => {
    await initialize([provider({ expires_on: new Date(Date.now() + 30_000).toISOString() })]);
    const first = auth.headers();
    const second = auth.headers();
    const refresh = http.expectOne('/.auth/refresh');
    expect(refresh.request.method).toBe('GET');
    refresh.flush('');
    await Promise.resolve();
    http.expectOne('/.auth/me').flush([provider({ access_token: 'refreshed-api-token' })]);
    const headers = await Promise.all([first, second]);
    for (const result of headers) {
      expect(result.get('Authorization')).toBe('Bearer refreshed-api-token');
    }
  });

  it.each([401, 403])('clears the session when token refresh is rejected (%s)', async (status) => {
    await initialize([provider({ expires_on: new Date(Date.now() - 1000).toISOString() })]);
    const rejected = expect(auth.headers()).rejects.toThrow('Sign-in needs to be renewed');
    http.expectOne('/.auth/refresh').flush(null, { status, statusText: 'Unauthorized' });
    await rejected;
    expect(auth.account()).toBeNull();
    http.expectNone('/.auth/me');
  });

  it('does not send an expired token even if the refresh endpoint returns success', async () => {
    const expired = provider({ expires_on: new Date(Date.now() - 1000).toISOString() });
    await initialize([expired]);
    const rejected = expect(auth.headers()).rejects.toThrow('Sign-in needs to be renewed');
    http.expectOne('/.auth/refresh').flush('');
    await Promise.resolve();
    http.expectOne('/.auth/me').flush([expired]);
    await rejected;
  });

  it.each([
    [{ access_token: undefined }, 'token store'],
    [{ access_token: '' }, 'token store'],
    [{ expires_on: undefined }, 'token expiration'],
    [{ expires_on: 'invalid' }, 'token expiration'],
    [{ provider_name: 'other' }, 'Microsoft user session'],
  ])('fails explicitly for unusable Easy Auth sessions (%j)', async (overrides, message) => {
    const initialized = auth.initialize();
    const rejected = expect(initialized).rejects.toThrow(message);
    http.expectOne('/.auth/me').flush([provider(overrides)]);
    await rejected;
    expect(auth.account()).toBeNull();
  });

  it('reports disabled Easy Auth instead of accepting an SPA fallback page as a session', async () => {
    const initialized = auth.initialize();
    const rejected = expect(initialized).rejects.toThrow('Easy Auth is unavailable');
    http.expectOne('/.auth/me').flush('<html>SPA fallback</html>');
    await rejected;
  });

  it('propagates session download failures instead of treating them as signed out', async () => {
    const initialized = auth.initialize();
    const rejected = expect(initialized).rejects.toMatchObject({ status: 503 });
    http.expectOne('/.auth/me').flush(null, { status: 503, statusText: 'Service Unavailable' });
    await rejected;
    expect(auth.configured()).toBe(false);
  });

  it('surfaces transient refresh failures and permits a later retry', async () => {
    await initialize([provider({ expires_on: new Date(Date.now() + 30_000).toISOString() })]);
    const rejected = expect(auth.headers()).rejects.toMatchObject({ status: 503 });
    http
      .expectOne('/.auth/refresh')
      .flush(null, { status: 503, statusText: 'Service Unavailable' });
    await rejected;
    const retried = auth.headers();
    http.expectOne('/.auth/refresh').flush('');
    await Promise.resolve();
    http.expectOne('/.auth/me').flush([provider()]);
    expect((await retried).get('Authorization')).toBe('Bearer backend-access-token');
  });

  it('skips Easy Auth and sends no bearer token for explicit local development bypass', async () => {
    TestBed.inject(ApiConfig).devAuthBypass = true;
    await auth.initialize();
    expect(auth.configured()).toBe(true);
    expect(auth.devBypass()).toBe(true);
    expect(auth.account()).toBeNull();
    expect((await auth.headers()).has('Authorization')).toBe(false);
    http.expectNone('/.auth/me');
  });
});
