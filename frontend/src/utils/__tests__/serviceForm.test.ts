import { describe, it, expect } from 'vitest'
import { serviceToForm, EMPTY_SERVICE_FORM } from '../serviceForm'

describe('serviceToForm', () => {
  it('maps a service onto string form fields', () => {
    expect(serviceToForm({ port: 443, protocol: 'udp', service_name: 'svc', path: '/x', host: 'svc.example.com', icon: 'database' })).toMatchObject({
      service_name: 'svc',
      port: '443',
      protocol: 'udp',
      path: '/x',
      host: 'svc.example.com',
      icon: 'database',
    })
  })

  it('carries what the service is for and whether the directory lists it', () => {
    expect(serviceToForm({ protocol: 'tcp', service_name: 'svc', description: 'Backups', directory: false })).toMatchObject({
      description: 'Backups',
      directory: false,
    })
  })

  it('blanks out absent port, path and host', () => {
    expect(serviceToForm({ protocol: 'tcp', service_name: 'svc' })).toMatchObject({
      service_name: 'svc',
      port: '',
      protocol: 'tcp',
      path: '',
      host: '',
      icon: undefined,
    })
  })

  it('keeps a brand icon key intact', () => {
    expect(serviceToForm({ protocol: 'tcp', service_name: 'plex', icon: 'brand:plex' }).icon).toBe('brand:plex')
  })

  it('starts from a blank tcp form', () => {
    expect(EMPTY_SERVICE_FORM).toMatchObject({ service_name: '', port: '', protocol: 'tcp', path: '', host: '' })
  })
})
