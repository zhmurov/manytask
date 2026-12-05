import {createRoot} from 'react-dom/client';
import {Button, ThemeProvider} from '@gravity-ui/uikit';
import '@gravity-ui/uikit/styles/styles.css';

const mount = document.querySelector<HTMLElement>('#gravity-catalog');
if (mount) {
  // Exercise the runtime on the catalog route while the existing Jinja catalog is visible.
  createRoot(mount).render(<ThemeProvider theme="light"><Button>Courses</Button></ThemeProvider>);
}
