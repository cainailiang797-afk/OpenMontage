module.exports = function loader() {
  return [
    "export const loadFont = () => ({ fontFamily: 'system-ui' });",
    "export const getInfo = () => ({});",
    "export const fontFamily = 'system-ui';",
    "export default { loadFont, getInfo, fontFamily };",
    "",
  ].join("\n");
};
