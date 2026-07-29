import { ApiError } from '../api/client'

type FrontendBootstrapOptions = {
  bootstrapSession: () => Promise<unknown>
  mountApplication: () => void
  mountFailure: (error: unknown) => void
}

export const isAuthenticationRedirect = (error: unknown) => error instanceof ApiError
  && error.status === 401

export async function startFrontend(options: FrontendBootstrapOptions) {
  try {
    await options.bootstrapSession()
    options.mountApplication()
  } catch (error) {
    if (!isAuthenticationRedirect(error)) options.mountFailure(error)
  }
}
