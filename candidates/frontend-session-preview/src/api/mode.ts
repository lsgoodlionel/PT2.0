export const apiMode = import.meta.env.VITE_API_MODE === 'mock' ? 'mock' : 'real'
export const isMock = apiMode === 'mock'
