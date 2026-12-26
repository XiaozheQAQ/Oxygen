import { createTheme, alpha } from '@mui/material/styles';

// MD3-inspired Oxygen theme: Google-blue primary, soft surfaces, generous radii.
const theme = createTheme({
  palette: {
    mode: 'light',
    primary: { main: '#0b57d0', contrastText: '#ffffff' },
    secondary: { main: '#e8f0fe', contrastText: '#0b57d0' },
    success: { main: '#1e8e3e' },
    error: { main: '#c5221f' },
    warning: { main: '#b06000' },
    background: { default: '#f6f8fc', paper: '#ffffff' },
    text: { primary: '#1f2733', secondary: '#5b6b82' },
    divider: '#e3e8f0',
  },
  shape: { borderRadius: 14 },
  typography: {
    fontFamily: 'system-ui, -apple-system, "Segoe UI", Roboto, "Microsoft YaHei", "PingFang SC", "Noto Sans SC", sans-serif',
    h5: { fontWeight: 700, letterSpacing: '-0.2px' },
    h6: { fontWeight: 700 },
    subtitle2: { fontWeight: 600 },
    button: { textTransform: 'none', fontWeight: 600 },
  },
  components: {
    MuiPaper: { defaultProps: { elevation: 0 } },
    MuiAppBar: {
      defaultProps: { elevation: 0, color: 'inherit' },
      styleOverrides: {
        root: { backgroundColor: 'rgba(255,255,255,.86)', backdropFilter: 'blur(10px)', borderBottom: '1px solid #e3e8f0' },
      },
    },
    MuiDrawer: {
      styleOverrides: {
        paper: { borderRight: '1px solid #e3e8f0', backgroundColor: '#f2f5fb' },
      },
    },
    MuiChip: { styleOverrides: { root: { fontWeight: 600 } } },
    MuiButton: {
      styleOverrides: { root: { borderRadius: 12 } },
    },
    MuiTextField: { defaultProps: { variant: 'outlined' } },
    MuiTooltip: { defaultProps: { arrow: true } },
  },
});

export default theme;
export { alpha };
