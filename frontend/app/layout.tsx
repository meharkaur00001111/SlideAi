import './globals.css';
import type { Metadata } from 'next';
export const metadata:Metadata={title:'PPT AI',description:'Create and edit professional AI presentations'};
export default function RootLayout({children}:{children:React.ReactNode}){return <html lang="en"><body>{children}</body></html>}
