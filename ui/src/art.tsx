// The xnloom mark, its wordmark and the Xnett mountain, sharp at every size. Their size is set where they are used.
import { type Brand, NAME, partWord } from './brand'

export const Logo = () => <img src="logo.svg" alt="" draggable={false} />      // relative: the pages may be served under a path

/** The name as the brand sets it: lower case, Space Grotesk, tight. A part ("desktop") follows in the accent colour. */
export const Wordmark = ({ part }: { part?: keyof Brand['parts'] }) => (
  <span className="wordmark">{NAME}{part && <span className="wordmark-part"> {partWord(part)}</span>}</span>
)

export const Mountain = () => (
  <svg viewBox="0 0 64 34" className="mountain" aria-hidden>
    <path fill="#0b7fb5" d="M0 33 17 13l7 6-13 14z" /><path fill="#0d9ddd" d="M17 13l7 6-8 14H0z" opacity=".75" />
    <path fill="#8fdcff" d="M33 1 22 16l6 3 5-5 6 5 5-2z" /><path fill="#0d9ddd" d="M22 16 12 33h12l9-19-5 5z" />
    <path fill="#0a6f9e" d="m44 17-5 2-6-5-4 19h14l5-9z" /><path fill="#3bbcf4" d="m50 13-6 7 5 4 4-3 11 12H50L40 22z" />
  </svg>
)
