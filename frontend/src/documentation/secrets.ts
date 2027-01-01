import { create } from 'zustand'

import type { SecretFinding, SecretsAnswer } from './types'

/**
 * The question asked before something that looks like a password is kept.
 *
 * The server does the looking and refuses with 409 until it has an answer.
 * `withSecrets` asks, then sends the same request again with it.
 */

interface Question {
  findings: SecretFinding[]
  /** Visitors read the page, so keeping a password there is not offered. */
  guide: boolean
  answer: (answer: SecretsAnswer | null) => void
}

export const useSecretsQuestion = create<{ question: Question | null }>()(() => ({ question: null }))

function ask(findings: SecretFinding[], guide: boolean): Promise<SecretsAnswer | null> {
  useSecretsQuestion.getState().question?.answer(null)
  return new Promise((resolve) => {
    useSecretsQuestion.setState({
      question: {
        findings,
        guide,
        answer: (answer) => {
          useSecretsQuestion.setState({ question: null })
          resolve(answer)
        },
      },
    })
  })
}

export async function withSecrets<T>(send: (answer?: SecretsAnswer) => Promise<T>): Promise<T> {
  try {
    return await send()
  } catch (error) {
    const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail as
      | { code?: string; guide?: boolean; findings?: SecretFinding[] }
      | undefined
    if (detail?.code !== 'secrets') throw error
    const answer = await ask(detail.findings ?? [], Boolean(detail.guide))
    if (answer === null) throw new NotSaved()
    return await send(answer)
  }
}

/** The user went back to take the password out. Nothing failed. */
export class NotSaved extends Error {}
