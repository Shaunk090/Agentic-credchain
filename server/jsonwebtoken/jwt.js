const jwt=require('jsonwebtoken');
const gentoken=(user)=>{
    const key=process.env.KEY;
    // Expires with the session cookie (7 days); the user is re-issued a token on next login
    const token=jwt.sign({firstname:user.firstName,email:user.email,id:user._id},key,{expiresIn:'7d'});
    return token;
}

module.exports={gentoken};