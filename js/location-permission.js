export async function mayLocateOnOpen(permissions = globalThis.navigator?.permissions) {
  if (!permissions?.query) return false;
  try {
    return (await permissions.query({ name: 'geolocation' })).state === 'granted';
  } catch {
    return false;
  }
}
