import { fileURLToPath } from 'url'
import { dirname, join } from 'path'

const currentDir = dirname(fileURLToPath(import.meta.url))

export default {
  content: [
    join(currentDir, 'app/**/*.{vue,js,ts}'),
  ],
  safelist: [
    { pattern: /text-white\/(22|28|30|38|45|48|55|60|70|75|78)/ },
    { pattern: /bg-white\/(5|6|7|8|9|10|12|15|20|25)/ },
    { pattern: /border-white\/(5|6|8|10|12|15|20)/ },
    { pattern: /text-rjl-red/ },
    { pattern: /bg-rjl-red/ },
  ],
  theme: {
    extend: {
      colors: {
        rjl: {
          red: '#C8102E',
          'red-dark': '#A80D25',
          'red-pale': '#FDF0F2',
        },
        surface: '#FAFAF8',
        'surface-warm': '#F3F0EB',
        border: '#E0DDD7',
      },
      fontFamily: {
        sans: ['Figtree', 'sans-serif'],
        serif: ['Source Serif 4', 'serif'],
      },
      fontSize: {
        base: '17px',
      },
      borderRadius: {
        DEFAULT: '12px',
        sm: '8px',
      }
    }
  }
}
